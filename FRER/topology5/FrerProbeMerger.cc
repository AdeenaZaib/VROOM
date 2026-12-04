//
// CARAZONE 03c -- FrerProbeMerger: INET StreamMerger + per-member-copy CSV log.
// See FrerProbeMerger.ned for the log format and the attack parameters.
//
#include <fstream>
#include <map>
#include <memory>
#include <set>

#include "inet/common/ModuleAccess.h"
#include "inet/common/SequenceNumberTag_m.h"
#include "inet/linklayer/common/InterfaceTag_m.h"
#include "inet/networklayer/common/NetworkInterface.h"
#include "inet/networklayer/contract/IInterfaceTable.h"
#include "inet/protocolelement/redundancy/StreamMerger.h"
#include "inet/protocolelement/redundancy/StreamTag_m.h"

#include "FrerCopyEvent.h"

namespace carazone {

using namespace inet;

class FrerProbeMerger : public StreamMerger
{
  protected:
    // one CSV per run, shared by all merger instances (keyed by file name)
    static std::map<std::string, std::weak_ptr<std::ofstream>> openLogs;
    std::shared_ptr<std::ofstream> log;
    std::string nodeName;
    IInterfaceTable *interfaceTable = nullptr;

    // attack (step 6): suppress one member in one zone
    bool attackEnabled = false;
    std::string attackMember;
    simtime_t attackStart, attackStop;
    double attackProbability = 1;
    bool attackDelayMode = false;     // step 8: "delay" instead of "drop"
    simtime_t attackDelay;
    std::set<Packet *> delayedPackets;

    struct Counters { long received = 0, accepted = 0, discarded = 0, suppressed = 0, delayed = 0; };
    std::map<std::string, Counters> counters;   // per member
    long unloggedStreamed = 0;

    // Task 32: live collector input, emitted next to each CSV row (see FrerCopyEvent.h)
    static simsignal_t frerCopySignal;    // accepted / discarded
    static simsignal_t frerTruthSignal;   // suppressed / delayed (ground truth)

  protected:
    virtual void initialize(int stage) override
    {
        StreamMerger::initialize(stage);
        if (stage == INITSTAGE_LOCAL) {
            nodeName = getContainingNode(this)->getFullName();
            interfaceTable = findModuleFromPar<IInterfaceTable>(par("interfaceTableModule"), this);
            attackEnabled = par("attackEnabled");
            attackMember = par("attackMember").stdstringValue();
            attackStart = par("attackStart");
            attackStop = par("attackStop");
            attackProbability = par("attackProbability");
            std::string mode = par("attackMode").stdstringValue();
            if (mode != "drop" && mode != "delay")
                throw cRuntimeError("attackMode must be \"drop\" or \"delay\", got \"%s\"", mode.c_str());
            attackDelayMode = mode == "delay";
            attackDelay = par("attackDelay");
            if (attackEnabled && attackDelayMode && attackDelay <= 0)
                throw cRuntimeError("attackMode=\"delay\" needs attackDelay > 0");
            if (attackEnabled && attackMember.empty())
                throw cRuntimeError("attackEnabled=true needs attackMember, e.g. \"frerRR_swRL\"");
            std::string fileName = par("logFile").stdstringValue();
            if (!fileName.empty()) {
                auto it = openLogs.find(fileName);
                if (it != openLogs.end())
                    log = it->second.lock();
                if (!log) {
                    log = std::make_shared<std::ofstream>(fileName, std::ios::out | std::ios::trunc);
                    if (!log->is_open())
                        throw cRuntimeError("Cannot open FRER log '%s'", fileName.c_str());
                    *log << "time,node,stream,member,ingress,seq,event\n";
                    openLogs[fileName] = log;
                }
            }
        }
    }

    // is this a member copy of a stream merged here? (member = input stream name)
    bool isMember(Packet *packet, std::string& member, std::string& stream) const
    {
        const auto& streamInd = packet->findTag<StreamInd>();
        if (streamInd == nullptr || !mapping->containsKey(streamInd->getStreamName()))
            return false;
        member = streamInd->getStreamName();
        stream = mapping->get(member.c_str()).stringValue();
        if (stream.empty())
            stream = member.substr(0, member.rfind('_'));
        return true;
    }

    void writeRow(Packet *packet, const std::string& member, const std::string& stream, const char *event)
    {
        if (!log)
            return;
        std::string ingress = "?";
        if (auto interfaceInd = packet->findTag<InterfaceInd>()) {
            auto networkInterface = interfaceTable ? interfaceTable->findInterfaceById(interfaceInd->getInterfaceId()) : nullptr;
            ingress = networkInterface ? networkInterface->getInterfaceName() : std::to_string(interfaceInd->getInterfaceId());
        }
        auto sequenceNumberInd = packet->findTag<SequenceNumberInd>();
        long seq = sequenceNumberInd ? sequenceNumberInd->getSequenceNumber() : -1;
        *log << simTime().str() << ',' << nodeName << ',' << stream << ',' << member << ','
             << ingress << ',' << seq << ',' << event << '\n';
    }

    // Task 32: same content as the CSV row, as a signal. Independent of logFile, and nothing is
    // built when no listener is subscribed. Uses no random numbers, so it cannot change a run.
    void emitCopy(Packet *packet, const std::string& member, const std::string& stream, FrerCopyEvent::Event event)
    {
        bool truth = event == FrerCopyEvent::SUPPRESSED || event == FrerCopyEvent::DELAYED;
        simsignal_t signal = truth ? frerTruthSignal : frerCopySignal;
        if (!mayHaveListeners(signal))
            return;
        FrerCopyEvent e;
        e.time = simTime();
        e.node = nodeName;
        e.stream = stream;
        e.member = member;
        auto sequenceNumberInd = packet->findTag<SequenceNumberInd>();
        e.seq = sequenceNumberInd ? sequenceNumberInd->getSequenceNumber() : -1;
        e.event = event;
        emit(signal, &e);
    }

    bool attackHits(const std::string& member)
    {
        if (!attackEnabled || member != attackMember)
            return false;
        simtime_t now = simTime();
        if (now < attackStart || (attackStop >= 0 && now >= attackStop))
            return false;
        return attackProbability >= 1 || uniform(0, 1) < attackProbability;
    }

    // the elimination step of PacketFilterBase::pushPacket, with logging
    void mergeAndForward(Packet *packet)
    {
        std::string member, stream;
        bool tracked = isMember(packet, member, stream);
        emit(packetPushedInSignal, packet);
        if (matchesPacket(packet)) {          // first copy of this sequence number
            if (tracked) {
                writeRow(packet, member, stream, "accepted");
                emitCopy(packet, member, stream, FrerCopyEvent::ACCEPTED);
                counters[member].accepted++;
            }
            processPacket(packet);
            handlePacketProcessed(packet);
            emit(packetPushedOutSignal, packet);
            pushOrSendPacket(packet, outputGate, consumer);
        }
        else {                                // duplicate -> eliminated
            if (tracked) {
                writeRow(packet, member, stream, "discarded");
                emitCopy(packet, member, stream, FrerCopyEvent::DISCARDED);
                counters[member].discarded++;
            }
            handlePacketProcessed(packet);
            PacketFilterBase::dropPacket(packet, DUPLICATE_DETECTED);
        }
    }

  public:
    // same as PacketFilterBase::pushPacket, plus one log row per member copy and the attack
    virtual void pushPacket(Packet *packet, const cGate *gate) override
    {
        Enter_Method("pushPacket");
        take(packet);
        checkPacketStreaming(nullptr);
        std::string member, stream;
        if (isMember(packet, member, stream)) {
            counters[member].received++;
            if (attackHits(member)) {
                if (attackDelayMode) {        // step 8: hold the copy back, then merge it as usual
                    writeRow(packet, member, stream, "delayed");
                    emitCopy(packet, member, stream, FrerCopyEvent::DELAYED);
                    counters[member].delayed++;
                    delayedPackets.insert(packet);
                    scheduleAfter(attackDelay, packet);
                }
                else {                        // step 6: this copy never reaches elimination
                    writeRow(packet, member, stream, "suppressed");
                    emitCopy(packet, member, stream, FrerCopyEvent::SUPPRESSED);
                    counters[member].suppressed++;
                    handlePacketProcessed(packet);
                    PacketFilterBase::dropPacket(packet, OTHER_PACKET_DROP);
                }
                return;
            }
        }
        mergeAndForward(packet);
    }

    // Packet streaming into the merger is not expected (DestreamingReceiver delivers whole
    // frames); if it ever happens the copy is still merged by the base class, just not logged.
    virtual void pushPacketStart(Packet *packet, const cGate *gate, bps datarate) override
    {
        unloggedStreamed++;
        StreamMerger::pushPacketStart(packet, gate, datarate);
    }

  protected:
    virtual void handleMessage(cMessage *message) override
    {
        auto packet = dynamic_cast<Packet *>(message);
        if (packet != nullptr && message->isSelfMessage() && delayedPackets.erase(packet))
            mergeAndForward(packet);          // a delayed copy re-enters elimination now
        else
            StreamMerger::handleMessage(message);
    }

    virtual ~FrerProbeMerger()
    {
        for (auto packet : delayedPackets)
            cancelAndDelete(packet);
    }

    virtual void finish() override
    {
        StreamMerger::finish();
        for (auto& [member, c] : counters) {
            recordScalar((member + ":received").c_str(), c.received);
            recordScalar((member + ":accepted").c_str(), c.accepted);
            recordScalar((member + ":discarded").c_str(), c.discarded);
            recordScalar((member + ":suppressed").c_str(), c.suppressed);
            recordScalar((member + ":delayed").c_str(), c.delayed);
        }
        if (unloggedStreamed > 0)
            EV_WARN << "FrerProbeMerger: " << unloggedStreamed << " streamed packets were not logged\n";
        if (log)
            log->flush();
    }
};

std::map<std::string, std::weak_ptr<std::ofstream>> FrerProbeMerger::openLogs;
simsignal_t FrerProbeMerger::frerCopySignal = cComponent::registerSignal("frerCopy");
simsignal_t FrerProbeMerger::frerTruthSignal = cComponent::registerSignal("frerTruth");

Define_Module(FrerProbeMerger);

} // namespace carazone
