//
// CARAZONE 03c -- 802.1CB merge point with per-member-copy logging.
//
// Drop-in replacement for INET's StreamMerger: the elimination logic is inherited unchanged,
// this module only records what it sees. Enabled in frer.ini with
//   **.streamRelay.merger.typename = "FrerProbeMerger"
//
// CSV log, one row per member copy reaching a merge switch:
//   time,node,stream,member,ingress,seq,event
//   member  = <stream>_<upstream switch>  (which ring direction the copy came from)
//   ingress = interface the copy arrived on
//   event   = accepted (first copy, forwarded) | discarded (duplicate, eliminated)
//           | suppressed (dropped by the attack -- GROUND TRUTH, never use as a feature)
//           | delayed    (held back by the attack; the same copy appears again later as
//                         accepted/discarded -- GROUND TRUTH, never use as a feature)
// The same per-copy record is the input of the real-time C++ collector later.
//
// Attack [03c step 6], off by default: in ONE zone, the copies of ONE member (one ring
// direction) are dropped before elimination, with probability attackProbability, inside
// [attackStart, attackStop). attackMember names are unique per zone, so the parameters can be
// set on every merger: only the target zone's merge switch ever sees that member.
// attackMode = "drop" suppresses the copy (step 6); "delay" holds it back by attackDelay and
// then lets it through elimination as usual (step 8: nothing is lost, only timing changes).
//
import inet.protocolelement.redundancy.StreamMerger;
import inet.queueing.contract.IPacketFilter;

simple FrerProbeMerger extends StreamMerger like IPacketFilter
{
    parameters:
        @class(carazone::FrerProbeMerger);
        string interfaceTableModule;      // set by StreamRelayLayer
        string logFile = default("");     // "" = no CSV; one file is shared by all mergers of a run
        bool attackEnabled = default(false);
        string attackMember = default("");          // e.g. "frerRR_swRL" (see frer_streams.json)
        double attackStart @unit(s) = default(0s);
        double attackStop @unit(s) = default(-1s);  // < 0: until the end of the run
        double attackProbability = default(1.0);    // fraction of that member's copies attacked
        string attackMode = default("drop");        // "drop" (step 6) or "delay" (step 8)
        double attackDelay @unit(s) = default(0s);  // for attackMode = "delay"
        // Task 32: live collector input, one per CSV row (payload: carazone::FrerCopyEvent)
        @signal[frerCopy];     // accepted / discarded -> features
        @signal[frerTruth];    // suppressed / delayed -> labels and latency only
}
