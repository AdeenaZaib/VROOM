//
// CARAZONE 03c -- FrerProbeMerger: INET StreamMerger + per-member-copy CSV log.
// See FrerProbeMerger.ned for the log format.
//
#include <fstream>
#include <map>
#include <memory>

#include "inet/common/ModuleAccess.h"
#include "inet/common/SequenceNumberTag_m.h"
#include "inet/linklayer/common/InterfaceTag_m.h"
#include "inet/networklayer/common/NetworkInterface.h"
#include "inet/networklayer/contract/IInterfaceTable.h"
#include "inet/protocolelement/redundancy/StreamMerger.h"
#include "inet/protocolelement/redundancy/StreamTag_m.h"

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

    struct Counters { long received = 0, accepted = 0, discarded = 0; };
    std::map<std::string, Counters> counters;   // per member
    long unloggedStreamed = 0;

  protected:
    virtual void initialize(int stage) override
    {
        StreamMerger::initialize(stage);
        if (stage == INITSTAGE_LOCAL) {
            nodeName = getContainingNode(this)->getFullName();
            interfaceTable = findModuleFromPar<IInterfaceTable>(par("interfaceTableModule"), this);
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

  public:
    // same as PacketFilterBase::pushPacket, plus one log row per member copy
    virtual void pushPacket(Packet *packet, const cGate *gate) override
    {
        Enter_Method("pushPacket");
        take(packet);
        checkPacketStreaming(nullptr);
        std::string member, stream;
        bool tracked = isMember(packet, member, stream);
        if (tracked)
            counters[member].received++;
        emit(packetPushedInSignal, packet);
        if (matchesPacket(packet)) {          // first copy of this sequence number
            if (tracked) { writeRow(packet, member, stream, "accepted"); counters[member].accepted++; }
            processPacket(packet);
            handlePacketProcessed(packet);
            emit(packetPushedOutSignal, packet);
            pushOrSendPacket(packet, outputGate, consumer);
        }
        else {                                // duplicate -> eliminated
            if (tracked) { writeRow(packet, member, stream, "discarded"); counters[member].discarded++; }
            handlePacketProcessed(packet);
            PacketFilterBase::dropPacket(packet, DUPLICATE_DETECTED);
        }
    }

    // Packet streaming into the merger is not expected (DestreamingReceiver delivers whole
    // frames); if it ever happens the copy is still merged by the base class, just not logged.
    virtual void pushPacketStart(Packet *packet, const cGate *gate, bps datarate) override
    {
        unloggedStreamed++;
        StreamMerger::pushPacketStart(packet, gate, datarate);
    }

  protected:
    virtual void finish() override
    {
        StreamMerger::finish();
        for (auto& [member, c] : counters) {
            recordScalar((member + ":received").c_str(), c.received);
            recordScalar((member + ":accepted").c_str(), c.accepted);
            recordScalar((member + ":discarded").c_str(), c.discarded);
        }
        if (unloggedStreamed > 0)
            EV_WARN << "FrerProbeMerger: " << unloggedStreamed << " streamed packets were not logged\n";
        if (log)
            log->flush();
    }
};

std::map<std::string, std::weak_ptr<std::ofstream>> FrerProbeMerger::openLogs;

Define_Module(FrerProbeMerger);

} // namespace carazone
