//
// CARAZONE live collector (Task 33), step 1: inputs only.
//
// Subscribes once, at the network module, to
//   timeChanged                 (clock of every zone node + masterClock)  -> gPTP offset input
//   pdelayChanged               (gptp of every zone node)
//   neighborRateRatioChanged    (gptp of every zone node)
//   gmRateRatioChanged          (gptp of every zone node)
//   frerCopy / frerTruth        (FrerProbeMerger, Task 32)
// and keeps only the sources the offline extractors use (FEATURE_MAP sections 2-3):
//   * timeChanged only if the source IS a zone node's clock module (P8: its underlyingClock also
//     emits timeChanged, which propagates up but is not in the .vec), or the master clock;
//   * the gptp signals only from zone nodes' gptp modules (masterClock is in no zone).
// Step 1 writes every accepted input to a raw CSV; check_raw.py compares them with the .vec /
// .frer.csv of the same run.
//
// Master clock (P1, option 2): the offline offset uses np.interp over the masterClock samples
// (one every 12.5 ms). To give the model exactly the training inputs, a node clock sample is held
// until the first master sample AFTER it arrives (<= 12.5 ms later) and then interpolated with
// numpy's formula. The direct reading (getClockTime) is kept only as a reference column.
//
// Step 2: the 22 FRER features per zone and window, as frer_extract.py (FEATURE_MAP section 5).
// Per zone it keeps the recent per-path arrivals, accepted/discarded events and a frame table
// (seq -> first copy per path). Window k = [k*step, k*step + window) is closed by a self-message at
// w1 + frerGrace (so a frame first seen just before w1 still gets its second copy) and computed by
// scanning the stored events of that window, exactly like the offline searchsorted cuts.
// Times are taken from the same decimal string the CSV holds (strtod), so every comparison and
// difference is the same double operation as in Python.
//
// Step 3: D5/D8 as zone_norm.py (FEATURE_MAP section 5b): per zone a frozen calibration from the
// run's own windows starting at calibStart .. scoreStart - window (median, max(1.4826*MAD, floor)),
// then from scoreStart on frer_skew_dev, frer_skew_ewma (decays on windows without skew) and
// frer_skew_sum8. All three are 0 before scoreStart.
//
// Step 4: the 18 gPTP features per zone and window, as extract_features_v2.compute_features
// (FEATURE_MAP section 4). Per node it keeps the recent clock offsets (master interpolated, P1),
// pdelay, nrr and gmrr samples. gPTP window k = [gptpStart + k*step, + window) is closed when a
// master clock sample at or after its end arrives: by then every clock sample inside it has its
// interpolated master time. Pooled statistics run over the zone's nodes in the zones order, as
// the offline concatenation does. Empty-window NaNs are forward-filled per zone, then 0.
//
// Step 5 (Task 34): the 18 cross-zone residuals <f>_xzresid = f - (5*mean_5zones(f) - f)/4
// (= f minus the mean of the other 4 zones), exactly as extract_combined.add_gptp_crosszone_
// residuals, after the fill. All zones are computed in this one module at the same window close,
// so no exchange between modules is needed. No events are scheduled and no random numbers are used, so the
// collector cannot change the simulation.
//
#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <deque>
#include <filesystem>
#include <fstream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

#include "inet/clock/contract/IClock.h"

#include "FrerCopyEvent.h"

namespace carazone {

using namespace omnetpp;

// CSV column order of frer_extract.py (dict insertion order of window_feats)
static const char *FRER_COLUMNS[] = {
    "n_short", "seqdev_short", "cad_short_mean", "cad_short_std", "cad_short_max",
    "n_long", "seqdev_long", "cad_long_mean", "cad_long_std", "cad_long_max",
    "single_count", "single_frac", "long_first_frac", "n_accepted", "dup_ratio", "ooo_count",
    "skew_mean", "skew_std", "skew_max", "skew_min", "flag_timeout", "flag_dup_ooo"};
// CSV column order of extract_features_v2.py (the 18 gPTP features)
static const char *GPTP_COLUMNS[] = {
    "offGM_mean_ns", "offGM_std_ns", "offGM_absmax_ns", "offGM_slope_nsps",
    "pdelay_mean_ns", "pdelay_std_ns", "pdelay_p99_ns", "pdelay_max_ns",
    "nrr_mean_ppm", "nrr_std_ppm", "nrr_max_ppm", "gmrr_mean_ppm", "gmrr_std_ppm", "gmrr_max_ppm",
    "n_clock", "n_pdelay", "stale_clock_ms", "stale_pdelay_ms"};
static const int GPTP_FILLED = 14;             // the first 14 are forward-filled (offGM_/pdelay_/nrr_/gmrr_)
static const double FRER_TIMEOUT = 1e-3;       // frer_extract.TIMEOUT
static const double FRER_TIMEOUT_GAP = 2e-3;   // frer_extract.TIMEOUT_GAP

class LiveCollector : public cSimpleModule, public cListener
{
  protected:
    struct Source { std::string node, zone; int idx = -1; };   // idx: gNodes index (-1: master)

    // ---- gPTP state (step 4) ----
    struct Sample { double t, v; };
    struct NodeSeries {
        std::deque<Sample> off, pdelay, nrr, gmrr;    // off: ns vs interpolated master; pdelay ns; ppm
        bool hasClock = false, hasPdelay = false;     // node has the series at all (offline: in dict)
    };
    struct GptpZone {
        std::string name;
        std::vector<int> nodes;                       // gNodes indices, zones-parameter order
        double lastValid[14];                         // forward fill of offGM_/pdelay_/nrr_/gmrr_
        bool hasValid[14] = {false};
    };
    std::vector<NodeSeries> gNodes;
    std::vector<GptpZone> gZones;
    double gptpStart = 1.0;
    long gptpNextWindow = 0;
    long gptpRows = 0;
    double endTime = -1;

    cModule *network = nullptr;
    std::map<const cComponent *, Source> clocks;   // zone nodes' clock modules (+ masterClock)
    std::map<const cComponent *, Source> gptps;    // zone nodes' gptp modules
    inet::IClock *masterClock = nullptr;

    simsignal_t timeChangedSignal = -1, pdelaySignal = -1, nrrSignal = -1, gmrrSignal = -1;
    simsignal_t frerCopySignal = -1, frerTruthSignal = -1;
    std::vector<simsignal_t> subscribed;

    // P1: node clock samples waiting for the next master sample (see header)
    struct PendingClock { simtime_t t; const Source *src; simtime_t value; simtime_t masterLive; };
    std::deque<PendingClock> pendingClock;
    bool haveMaster = false;
    double prevMasterT = 0, prevMasterV = 0;   // last master sample received
    const cComponent *masterClockModule = nullptr;

    std::ofstream rawGptp, rawFrer, featFrer, featGptp;

    // ---- FRER state (step 2) ----
    enum { SHORT = 0, LONG = 1 };
    struct PathArrival { double t; double gapUs; bool hasGap; };
    struct Frame { double t[2] = {NAN, NAN}; };          // first copy per path, NaN = not seen
    struct FrerZone {
        std::string name;
        std::deque<PathArrival> arrivals[2];
        double lastArrival[2] = {0, 0};
        bool hasLast[2] = {false, false};
        std::map<long, Frame> frames;                     // seq -> frame
        long evictedMaxSeq = -1;                          // frames up to here were dropped
        std::deque<std::pair<double, long>> accepted;     // (time, seq), time order
        std::deque<double> discarded;
        // D5 / D8
        std::vector<double> calib;                        // skew_mean of calibration windows with skew
        bool calibrated = false, calibOk = false;
        double calibMedian = 0, calibSpread = 0;
        double ewma = 0;
        std::vector<double> devHistory;                   // dev of every scored window
    };
    std::map<std::string, std::pair<int, int>> memberMap; // member -> (zone index, path)
    std::vector<FrerZone> frerZones;
    double window = 0.25, step = 0.125, outputFrom = 1.0;
    double frerPeriod = 1e-3, frerGrace = 1e-3, frerFrameHorizon = 1.0;
    double calibStart = 1.0, scoreStart = 3.0, spreadFloorUs = 0.1, madScale = 1.4826, ewmaLambda = 0.2;
    int sumN = 8;
    cMessage *frerTimer = nullptr;
    long frerNextWindow = 0;                              // index k of the next window to close
    long frerRows = 0;
    long nClock = 0, nPdelay = 0, nNrr = 0, nGmrr = 0, nCopy = 0, nTruth = 0, nIgnored = 0;

  protected:
    virtual void initialize() override
    {
        network = getParentModule();
        timeChangedSignal = registerSignal("timeChanged");
        pdelaySignal = registerSignal("pdelayChanged");
        nrrSignal = registerSignal("neighborRateRatioChanged");
        gmrrSignal = registerSignal("gmRateRatioChanged");
        frerCopySignal = registerSignal("frerCopy");
        frerTruthSignal = registerSignal("frerTruth");

        // zones: "FL:a,b,c;FR:..."
        std::stringstream zs(par("zones").stdstringValue());
        std::string zoneSpec;
        while (std::getline(zs, zoneSpec, ';')) {
            auto colon = zoneSpec.find(':');
            if (colon == std::string::npos)
                throw cRuntimeError("bad zones entry '%s'", zoneSpec.c_str());
            std::string zone = zoneSpec.substr(0, colon);
            gZones.emplace_back();
            gZones.back().name = zone;
            std::stringstream ns(zoneSpec.substr(colon + 1));
            std::string node;
            while (std::getline(ns, node, ',')) {
                cModule *n = network->getSubmodule(node.c_str());
                if (!n)
                    throw cRuntimeError("zone %s: node '%s' not found", zone.c_str(), node.c_str());
                cModule *clock = n->getSubmodule("clock");
                cModule *gptp = n->getSubmodule("gptp");
                if (!clock || !gptp)
                    throw cRuntimeError("node '%s' has no clock or gptp submodule", node.c_str());
                int idx = gNodes.size();
                gNodes.emplace_back();
                gZones.back().nodes.push_back(idx);
                clocks[clock] = {node, zone, idx};
                gptps[gptp] = {node, zone, idx};
            }
        }
        std::string masterNode = par("masterClockNode").stdstringValue();
        cModule *mn = network->getSubmodule(masterNode.c_str());
        cModule *mc = mn ? mn->getSubmodule("clock") : nullptr;
        if (!mc)
            throw cRuntimeError("master clock '%s.clock' not found", masterNode.c_str());
        masterClock = check_and_cast<inet::IClock *>(mc);
        clocks[mc] = {masterNode, "-", -1};
        masterClockModule = mc;

        for (simsignal_t s : {timeChangedSignal, pdelaySignal, nrrSignal, gmrrSignal, frerCopySignal, frerTruthSignal}) {
            network->subscribe(s, this);
            subscribed.push_back(s);
        }

        window = par("window").doubleValue();
        step = par("step").doubleValue();
        outputFrom = par("outputFrom").doubleValue();
        frerPeriod = par("frerPeriod").doubleValue();
        frerGrace = par("frerGrace").doubleValue();
        frerFrameHorizon = par("frerFrameHorizon").doubleValue();
        calibStart = par("calibStart").doubleValue();
        scoreStart = par("scoreStart").doubleValue();
        spreadFloorUs = par("spreadFloorUs").doubleValue();
        madScale = par("madScale").doubleValue();
        ewmaLambda = par("ewmaLambda").doubleValue();
        sumN = par("sumN").intValue();
        {
            std::stringstream ms(par("frerMembers").stdstringValue());
            std::string entry;
            std::map<std::string, int> zoneIndex;
            while (ms >> entry) {
                auto c1 = entry.find(':'), c2 = entry.rfind(':');
                if (c1 == std::string::npos || c1 == c2)
                    throw cRuntimeError("bad frerMembers entry '%s'", entry.c_str());
                std::string member = entry.substr(0, c1), zone = entry.substr(c1 + 1, c2 - c1 - 1), path = entry.substr(c2 + 1);
                if (path != "short" && path != "long")
                    throw cRuntimeError("frerMembers entry '%s': path must be short or long", entry.c_str());
                if (!zoneIndex.count(zone)) {
                    zoneIndex[zone] = frerZones.size();
                    frerZones.emplace_back();
                    frerZones.back().name = zone;
                }
                memberMap[member] = {zoneIndex[zone], path == "short" ? SHORT : LONG};
            }
        }
        gptpStart = par("gptpStart").doubleValue();
        frerTimer = new cMessage("frerWindowClose");
        scheduleAt(SimTime(window + frerGrace), frerTimer);       // window 0 = [0, window)

        if (par("writeFeatures").boolValue()) {
            featGptp.open(runFileBase() + ".live_gptp_features.csv", std::ios::out | std::ios::trunc);
            if (!featGptp.is_open())
                throw cRuntimeError("cannot open the gPTP feature file");
            featGptp << "zone,window_start,window_end";
            for (const char *c : GPTP_COLUMNS)
                featGptp << ',' << c;
            for (const char *c : GPTP_COLUMNS)
                featGptp << ',' << c << "_xzresid";
            featGptp << '\n';
            featFrer.open(runFileBase() + ".live_frer_features.csv", std::ios::out | std::ios::trunc);
            if (!featFrer.is_open())
                throw cRuntimeError("cannot open the FRER feature file");
            featFrer << "zone_name,window_start,window_end";
            for (const char *f : FRER_COLUMNS)
                featFrer << ",frer_" << f;
            featFrer << ",frer_skew_dev,frer_skew_ewma,frer_skew_sum8\n";
        }

        if (par("writeRaw").boolValue()) {
            std::string base = runFileBase();
            rawGptp.open(base + ".live_gptp.csv", std::ios::out | std::ios::trunc);
            rawFrer.open(base + ".live_frer.csv", std::ios::out | std::ios::trunc);
            if (!rawGptp.is_open() || !rawFrer.is_open())
                throw cRuntimeError("cannot open raw output files '%s.live_*.csv'", base.c_str());
            rawGptp << "time,node,zone,signal,value,master_interp,master_live\n";
            rawFrer << "time,node,stream,member,seq,event\n";
        }
    }

    // <resultdir>/<configname>-<iterationvarsf>#<repetition>, the same name as the .frer.csv
    std::string runFileBase()
    {
        cConfigurationEx *cfg = getEnvir()->getConfigEx();
        auto var = [cfg](const char *name) {
            const char *v = cfg->getVariable(name);
            return std::string(v ? v : "");
        };
        std::string dir = var("resultdir");
        if (dir.empty())
            dir = ".";
        std::filesystem::create_directories(dir);
        return dir + "/" + var("configname") + "-" + var("iterationvarsf") + "#" + var("repetition");
    }

    // the double Python gets from the recorded decimal (same as strtod / float(str))
    static double toD(const SimTime& t) { return std::strtod(t.str().c_str(), nullptr); }

    // np.interp(t, xp, fp) with xp/fp = master samples, for the case prev.t <= t < cur.t
    // (or t before the first master sample -> fp[0]; after the last one -> fp[-1])
    static double interp(double t, double t0, double v0, double t1, double v1)
    {
        double slope = (v1 - v0) / (t1 - t0);
        return slope * (t - t0) + v0;
    }

    // a clock sample is complete: master time known -> offset sample + raw row
    void clockSampleReady(const PendingClock& p, double masterInterp)
    {
        NodeSeries& ns = gNodes[p.src->idx];
        ns.off.push_back({toD(p.t), (toD(p.value) - masterInterp) * 1e9});
        ns.hasClock = true;
        if (rawGptp.is_open()) {
            char buf[40];
            snprintf(buf, sizeof(buf), "%.17g", masterInterp);
            rawGptp << p.t.str() << ',' << p.src->node << ',' << p.src->zone << ",timeChanged,"
                    << p.value.str() << ',' << buf << ',' << p.masterLive.str() << '\n';
        }
    }

    // a master sample at (tm, vm) arrived: resolve every held sample with t < tm
    void masterSample(double tm, double vm)
    {
        while (!pendingClock.empty() && toD(pendingClock.front().t) < tm) {
            const PendingClock& p = pendingClock.front();
            double t = toD(p.t);
            double m = haveMaster ? interp(t, prevMasterT, prevMasterV, tm, vm) : vm;   // before 1st -> fp[0]
            clockSampleReady(p, m);
            pendingClock.pop_front();
        }
        haveMaster = true;
        prevMasterT = tm;
        prevMasterV = vm;
        // every clock sample before tm is resolved -> close the gPTP windows that end by tm
        while (gptpStart + gptpNextWindow * step + window <= tm)
            closeGptpWindow(gptpNextWindow++);
    }

    // end of run: samples after the last master sample get its value (np.interp: fp[-1])
    void flushPendingClock()
    {
        for (const auto& p : pendingClock)
            clockSampleReady(p, haveMaster ? prevMasterV : toD(p.masterLive));
        pendingClock.clear();
    }

    // numpy: mean, and std = sqrt(mean(|x - mean|^2)) (ddof 0, two passes)
    static double mean(const std::vector<double>& x)
    {
        double s = 0;
        for (double v : x) s += v;
        return s / x.size();
    }
    static double stdev(const std::vector<double>& x)
    {
        double m = mean(x), s = 0;
        for (double v : x) s += (v - m) * (v - m);
        return std::sqrt(s / x.size());
    }

    // one observable copy (accepted / discarded) at its zone's merge switch
    void frerCopy(const FrerCopyEvent *e)
    {
        auto mit = memberMap.find(e->member);
        if (mit == memberMap.end()) { nIgnored++; return; }
        FrerZone& z = frerZones[mit->second.first];
        int path = mit->second.second;
        double t = std::strtod(e->time.str().c_str(), nullptr);   // same double as float(csv "time")

        if (e->event == FrerCopyEvent::ACCEPTED)
            z.accepted.push_back({t, e->seq});
        else
            z.discarded.push_back(t);

        // per frame: first copy per path (offline: groupby(seq, role).time.min())
        bool firstOnPath = true;
        auto fit = z.frames.find(e->seq);
        if (fit != z.frames.end()) {
            if (std::isnan(fit->second.t[path]))
                fit->second.t[path] = t;
            else
                firstOnPath = false;                    // same seq again on the same path: min is kept
        }
        else if (e->seq > z.evictedMaxSeq) {
            Frame f;
            f.t[path] = t;
            z.frames[e->seq] = f;
        }
        // else: a copy of a frame dropped from the table (> frerFrameHorizon late, see P5)

        // per path: arrival series of first copies, gap to the previous one (us)
        if (firstOnPath) {
            PathArrival a{t, 0, false};
            if (z.hasLast[path]) { a.gapUs = (t - z.lastArrival[path]) * 1e6; a.hasGap = true; }
            z.arrivals[path].push_back(a);
            z.lastArrival[path] = t;
            z.hasLast[path] = true;
        }
    }

    // features of window [w0, w1) for one zone, in FRER_COLUMNS order (frer_extract.window_feats)
    std::vector<double> frerWindowFeatures(const FrerZone& z, double w0, double w1) const
    {
        std::vector<double> f;
        double cadMax[2];
        for (int p : {SHORT, LONG}) {
            long n = 0;
            std::vector<double> gaps;
            bool haveLast = false;
            double last = 0;
            for (const auto& a : z.arrivals[p]) {
                if (a.t < w0) continue;
                if (a.t >= w1) break;
                n++;
                if (a.hasGap) gaps.push_back(a.gapUs);   // gaps ending inside the window
                last = a.t; haveLast = true;
            }
            double openGap = haveLast ? (w1 - last) * 1e6 : (w1 - w0) * 1e6;
            double gmax = 0.0;
            for (double g : gaps) gmax = std::max(gmax, g);
            if (gaps.empty()) gmax = 0.0;
            cadMax[p] = std::max(gmax, openGap);
            f.push_back(n);
            f.push_back(n - (w1 - w0) / frerPeriod);
            f.push_back(gaps.empty() ? 0.0 : mean(gaps));
            f.push_back(gaps.empty() ? 0.0 : stdev(gaps));
            f.push_back(cadMax[p]);
        }
        // frames by first-seen time; skew by short-path time (frames with both copies)
        long nFrames = 0, nSingle = 0, nLongFirst = 0;
        std::vector<std::pair<double, double>> skew;     // (t_short, skew us), sorted below
        for (const auto& [seq, fr] : z.frames) {
            double ts = fr.t[SHORT], tl = fr.t[LONG];
            bool hs = !std::isnan(ts), hl = !std::isnan(tl);
            double tFirst = !hs ? tl : !hl ? ts : std::min(ts, tl);
            if (tFirst >= w0 && tFirst < w1) {
                nFrames++;
                if (!hs || !hl || std::fabs(tl - ts) > FRER_TIMEOUT) nSingle++;
                if (hl && (!hs || tl < ts)) nLongFirst++;
            }
            if (hs && hl && ts >= w0 && ts < w1)
                skew.push_back({ts, (tl - ts) * 1e6});
        }
        f.push_back(nSingle);
        f.push_back(nFrames ? (double)nSingle / nFrames : 0.0);
        f.push_back(nFrames ? (double)nLongFirst / nFrames : 0.0);
        long nAcc = 0, ooo = 0, nDis = 0;
        bool havePrev = false;
        long prevSeq = 0;
        for (const auto& [t, seq] : z.accepted) {
            if (t < w0) continue;
            if (t >= w1) break;
            nAcc++;
            if (havePrev && seq - prevSeq <= 0) ooo++;
            prevSeq = seq; havePrev = true;
        }
        for (double t : z.discarded) {
            if (t < w0) continue;
            if (t >= w1) break;
            nDis++;
        }
        f.push_back(nAcc);
        f.push_back(nAcc ? (double)nDis / nAcc : 0.0);
        f.push_back(ooo);
        std::sort(skew.begin(), skew.end());             // offline sums in t_short order
        std::vector<double> sk;
        for (auto& p : skew) sk.push_back(p.second);
        double smax = 0, smin = 0;
        if (!sk.empty()) { smax = *std::max_element(sk.begin(), sk.end()); smin = *std::min_element(sk.begin(), sk.end()); }
        f.push_back(sk.empty() ? 0.0 : mean(sk));
        f.push_back(sk.empty() ? 0.0 : stdev(sk));
        f.push_back(smax);
        f.push_back(smin);
        f.push_back(std::max(cadMax[SHORT], cadMax[LONG]) > FRER_TIMEOUT_GAP * 1e6 ? 1 : 0);
        f.push_back(ooo > 0 ? 1 : 0);
        return f;
    }

    // np.percentile(x, q) with the default "linear" method (numpy's _lerp)
    static double percentile(std::vector<double> x, double q)
    {
        std::sort(x.begin(), x.end());
        double vi = q / 100.0 * (x.size() - 1);
        size_t lo = (size_t)std::floor(vi);
        size_t hi = std::min(lo + 1, x.size() - 1);
        double g = vi - lo, a = x[lo], b = x[hi], d = b - a;
        return g >= 0.5 ? b - d * (1 - g) : a + d * g;
    }

    // extract_features_v2.safe_slope: least squares slope of v over t, NaN if < 3 points
    static double safeSlope(const std::vector<double>& t, const std::vector<double>& v)
    {
        if (t.size() < 3) return NAN;
        double tm = mean(t), den = 0, num = 0;
        for (size_t i = 0; i < t.size(); i++) { double tc = t[i] - tm; den += tc * tc; num += tc * v[i]; }
        if (den <= 1e-18) return NAN;
        return num / den;
    }

    // largest gap inside [lo, hi) for one node's series, edges included (extract_features_v2.max_gap_ms)
    static double maxGapMs(const std::deque<Sample>& s, double lo, double hi)
    {
        double prev = lo, gap = 0;
        for (const auto& x : s) {
            if (x.t < lo) continue;
            if (x.t >= hi) break;
            gap = std::max(gap, x.t - prev);
            prev = x.t;
        }
        return std::max(gap, hi - prev) * 1000;
    }

    // the 18 gPTP features of one zone and window (extract_features_v2.compute_features)
    std::vector<double> gptpWindowFeatures(GptpZone& gz, double lo, double hi)
    {
        auto pooled = [&](std::deque<Sample> NodeSeries::*series) {
            std::vector<double> out;
            for (int n : gz.nodes)
                for (const auto& x : gNodes[n].*series) {
                    if (x.t < lo) continue;
                    if (x.t >= hi) break;
                    out.push_back(x.v);
                }
            return out;
        };
        std::vector<double> f;
        // offsets
        std::vector<double> o = pooled(&NodeSeries::off);
        double amax = 0;
        for (double v : o) amax = std::max(amax, std::fabs(v));
        f.push_back(o.empty() ? NAN : mean(o));
        f.push_back(o.size() > 1 ? stdev(o) : NAN);
        f.push_back(o.empty() ? NAN : amax);
        std::vector<double> slopes;
        for (int n : gz.nodes) {
            std::vector<double> t, v;
            for (const auto& x : gNodes[n].off) {
                if (x.t < lo) continue;
                if (x.t >= hi) break;
                t.push_back(x.t); v.push_back(x.v);
            }
            if (t.size() >= 3) {
                double sl = safeSlope(t, v);
                if (std::isfinite(sl)) slopes.push_back(sl);
            }
        }
        f.push_back(slopes.empty() ? NAN : mean(slopes));
        // pdelay
        std::vector<double> p = pooled(&NodeSeries::pdelay);
        double pmax = p.empty() ? NAN : *std::max_element(p.begin(), p.end());
        f.push_back(p.empty() ? NAN : mean(p));
        f.push_back(p.empty() ? NAN : p.size() > 1 ? stdev(p) : 0.0);
        f.push_back(p.empty() ? NAN : percentile(p, 99));
        f.push_back(pmax);
        // rate ratios (stats3: mean, std or 0 for one sample, max)
        for (auto series : {&NodeSeries::nrr, &NodeSeries::gmrr}) {
            std::vector<double> r = pooled(series);
            f.push_back(r.empty() ? NAN : mean(r));
            f.push_back(r.empty() ? NAN : r.size() > 1 ? stdev(r) : 0.0);
            f.push_back(r.empty() ? NAN : *std::max_element(r.begin(), r.end()));
        }
        // counts
        f.push_back(o.size());
        f.push_back(p.size());
        // largest update gaps: max over the zone's nodes that have the series at all
        double sc = NAN, sp = NAN;
        for (int n : gz.nodes) {
            if (gNodes[n].hasClock) { double g = maxGapMs(gNodes[n].off, lo, hi); sc = std::isnan(sc) ? g : std::max(sc, g); }
            if (gNodes[n].hasPdelay) { double g = maxGapMs(gNodes[n].pdelay, lo, hi); sp = std::isnan(sp) ? g : std::max(sp, g); }
        }
        if (std::isnan(sc) || std::isnan(sp))
            EV_WARN << "LiveCollector: zone " << gz.name << " has no clock or pdelay series (offline fills the run max)" << EV_ENDL;
        f.push_back(sc);
        f.push_back(sp);
        // forward fill (offline: groupby(zone).ffill().fillna(0) on the first 14 columns)
        for (int i = 0; i < GPTP_FILLED; i++) {
            if (std::isnan(f[i]))
                f[i] = gz.hasValid[i] ? gz.lastValid[i] : 0.0;
            else { gz.lastValid[i] = f[i]; gz.hasValid[i] = true; }
        }
        return f;
    }

    void closeGptpWindow(long k)
    {
        double lo = gptpStart + k * step, hi = lo + window;
        std::vector<std::vector<double>> fz;
        for (auto& gz : gZones)
            fz.push_back(gptpWindowFeatures(gz, lo, hi));
        // residuals: mean over all zones (zones order, as the pandas group), then f - (n*mean - f)/(n-1)
        size_t nz = fz.size(), nf = fz.empty() ? 0 : fz[0].size();
        std::vector<double> zoneMean(nf, 0.0);
        for (size_t j = 0; j < nf; j++) {
            double sum = 0;
            for (size_t z = 0; z < nz; z++) sum += fz[z][j];
            zoneMean[j] = sum / nz;
        }
        for (size_t z = 0; z < nz; z++) {
            std::vector<double> f = fz[z];
            for (size_t j = 0; j < nf; j++)
                f.push_back(fz[z][j] - ((double)nz * zoneMean[j] - fz[z][j]) / (nz - 1));
            if (featGptp.is_open()) {
                char buf[40];
                featGptp << gZones[z].name << ',' << lo << ',' << hi;
                for (double v : f) { snprintf(buf, sizeof(buf), "%.17g", v); featGptp << ',' << buf; }
                featGptp << '\n';
                gptpRows++;
            }
        }
        double next = gptpStart + (k + 1) * step;   // drop what the next window doesn't need
        for (auto& ns : gNodes)
            for (auto series : {&ns.off, &ns.pdelay, &ns.nrr, &ns.gmrr})
                while (!series->empty() && series->front().t < next) series->pop_front();
    }

    // numpy median (mean of the two middle values for an even count)
    static double median(std::vector<double> x)
    {
        std::sort(x.begin(), x.end());
        size_t n = x.size();
        return n % 2 ? x[n / 2] : (x[n / 2 - 1] + x[n / 2]) / 2;
    }

    // D5/D8 for one zone's window (zone_norm._one), windows passed in time order
    void skewTrend(FrerZone& z, double w0, const std::vector<double>& f, double& dev, double& ewma, double& sum8)
    {
        double skewMean = f[16], skewMax = f[18], skewMin = f[19];
        bool has = !(skewMean == 0.0 && skewMin == 0.0 && skewMax == 0.0);
        dev = ewma = sum8 = 0;
        if (w0 >= calibStart - 1e-9 && w0 + window <= scoreStart + 1e-9) {
            if (has) z.calib.push_back(skewMean);
            return;
        }
        if (w0 < scoreStart - 1e-9)
            return;
        if (!z.calibrated) {                              // first scored window: freeze the baseline
            z.calibrated = true;
            z.calibOk = !z.calib.empty();
            if (z.calibOk) {
                z.calibMedian = median(z.calib);
                std::vector<double> absdev;
                for (double v : z.calib) absdev.push_back(std::fabs(v - z.calibMedian));
                z.calibSpread = std::max(madScale * median(absdev), spreadFloorUs);
            }
            else   // zone_norm.py raises here; live: no baseline -> dev stays 0
                EV_WARN << "LiveCollector: zone " << z.name << " has no calibration window with skew" << EV_ENDL;
        }
        if (has && z.calibOk)
            dev = (skewMean - z.calibMedian) / z.calibSpread;
        z.ewma = ewmaLambda * dev + (1 - ewmaLambda) * z.ewma;
        ewma = z.ewma;
        z.devHistory.push_back(dev);
        size_t from = z.devHistory.size() > (size_t)sumN ? z.devHistory.size() - sumN : 0;
        for (size_t i = from; i < z.devHistory.size(); i++)   // python sum(): left to right from 0
            sum8 += z.devHistory[i];
    }

    // close window k: features for every zone, then drop what no later window needs
    void closeFrerWindow(long k)
    {
        double w0 = k * step, w1 = w0 + window;
        for (auto& z : frerZones) {
            std::vector<double> f = frerWindowFeatures(z, w0, w1);
            double dev, ewma, sum8;
            skewTrend(z, w0, f, dev, ewma, sum8);
            f.push_back(dev);
            f.push_back(ewma);
            f.push_back(sum8);
            if (featFrer.is_open() && w0 >= outputFrom - 1e-9) {
                char buf[40];
                featFrer << z.name << ',' << w0 << ',' << w1;
                for (double v : f) { snprintf(buf, sizeof(buf), "%.17g", v); featFrer << ',' << buf; }
                featFrer << '\n';
                frerRows++;
            }
            double next = (k + 1) * step;                 // start of the next window
            for (int p : {SHORT, LONG})
                while (!z.arrivals[p].empty() && z.arrivals[p].front().t < next) z.arrivals[p].pop_front();
            while (!z.accepted.empty() && z.accepted.front().first < next) z.accepted.pop_front();
            while (!z.discarded.empty() && z.discarded.front() < next) z.discarded.pop_front();
            for (auto it = z.frames.begin(); it != z.frames.end();) {
                double ts = it->second.t[SHORT], tl = it->second.t[LONG];
                double tFirst = std::isnan(ts) ? tl : std::isnan(tl) ? ts : std::min(ts, tl);
                if (tFirst < next - frerFrameHorizon) {
                    z.evictedMaxSeq = std::max(z.evictedMaxSeq, it->first);
                    it = z.frames.erase(it);
                }
                else
                    ++it;
            }
        }
    }

    virtual void handleMessage(cMessage *msg) override
    {
        if (msg != frerTimer)
            throw cRuntimeError("unexpected message");
        closeFrerWindow(frerNextWindow++);
        scheduleAt(SimTime(frerNextWindow * step + window + frerGrace), frerTimer);
    }

  public:
    using cListener::receiveSignal;

    // timeChanged (clock time) and pdelayChanged (s) are both simtime_t
    virtual void receiveSignal(cComponent *source, simsignal_t id, const SimTime& value, cObject *details) override
    {
        if (id == timeChangedSignal) {
            auto it = clocks.find(source);
            if (it == clocks.end()) { nIgnored++; return; }   // e.g. clock.underlyingClock (P8)
            if (source == masterClockModule) {
                if (rawGptp.is_open())
                    rawGptp << simTime().str() << ",masterClock,-,timeChanged," << value.str() << ",,\n";
                masterSample(toD(simTime()), toD(value));
                return;
            }
            nClock++;
            pendingClock.push_back({simTime(), &it->second, value, masterClock->getClockTime().asSimTime()});
        }
        else if (id == pdelaySignal) {
            auto it = gptps.find(source);
            if (it == gptps.end()) { nIgnored++; return; }    // masterClock's gptp
            nPdelay++;
            gNodes[it->second.idx].pdelay.push_back({toD(simTime()), toD(value) * 1e9});
            gNodes[it->second.idx].hasPdelay = true;
            if (rawGptp.is_open())
                rawGptp << simTime().str() << ',' << it->second.node << ',' << it->second.zone
                        << ",pdelay," << value.str() << ",\n";
        }
    }

    // neighborRateRatioChanged / gmRateRatioChanged
    virtual void receiveSignal(cComponent *source, simsignal_t id, double value, cObject *details) override
    {
        if (id != nrrSignal && id != gmrrSignal)
            return;
        auto it = gptps.find(source);
        if (it == gptps.end()) { nIgnored++; return; }
        (id == nrrSignal ? nNrr : nGmrr)++;
        auto& series = id == nrrSignal ? gNodes[it->second.idx].nrr : gNodes[it->second.idx].gmrr;
        series.push_back({toD(simTime()), std::fabs(value - 1) * 1e6});
        if (rawGptp.is_open()) {
            char buf[32];
            snprintf(buf, sizeof(buf), "%.17g", value);
            rawGptp << simTime().str() << ',' << it->second.node << ',' << it->second.zone << ','
                    << (id == nrrSignal ? "neighborRateRatio" : "gmRateRatio") << ',' << buf << ",\n";
        }
    }

    // frerCopy / frerTruth (FrerCopyEvent, emitted on the stack: copy, don't keep the pointer)
    virtual void receiveSignal(cComponent *source, simsignal_t id, cObject *obj, cObject *details) override
    {
        if (id != frerCopySignal && id != frerTruthSignal)
            return;
        auto e = check_and_cast<FrerCopyEvent *>(obj);
        (id == frerCopySignal ? nCopy : nTruth)++;
        if (id == frerCopySignal)
            frerCopy(e);
        if (rawFrer.is_open())
            rawFrer << e->time.str() << ',' << e->node << ',' << e->stream << ',' << e->member << ','
                    << e->seq << ',' << FrerCopyEvent::eventName(e->event) << '\n';
    }

  protected:
    // files stay open after finish(): the clocks emit one more timeChanged in their own finish()
    virtual void finish() override
    {
        // windows that end by the end of the run but close after it (w1 + grace > limit)
        double end = simTime().dbl();
        while (frerNextWindow * step + window <= end + 1e-9)
            closeFrerWindow(frerNextWindow++);
        featFrer.flush();
        endTime = simTime().dbl();
        EV_INFO << "LiveCollector: clock " << nClock << ", pdelay " << nPdelay << ", nrr " << nNrr
                << ", gmrr " << nGmrr << ", frerCopy " << nCopy << ", frerTruth " << nTruth
                << ", ignored " << nIgnored << ", FRER feature rows " << frerRows
                << ", gPTP feature rows so far " << gptpRows << EV_ENDL;
        rawGptp.flush();
        rawFrer.flush();          // pending clock samples are flushed in the destructor
    }

    virtual ~LiveCollector()
    {
        cancelAndDelete(frerTimer);
        flushPendingClock();      // after every finish(): the clocks emit once more in theirs
        // gPTP windows that end by the end of the run and were not closed by a master sample
        while (endTime >= 0 && gptpStart + gptpNextWindow * step + window <= endTime + 1e-9)
            closeGptpWindow(gptpNextWindow++);
        featGptp.flush();
        if (network)
            for (simsignal_t s : subscribed)
                if (network->isSubscribed(s, this))
                    network->unsubscribe(s, this);
    }
};

Define_Module(LiveCollector);

} // namespace carazone
