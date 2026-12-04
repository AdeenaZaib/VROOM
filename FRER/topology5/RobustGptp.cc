//
// CARAZONE 03c -- RobustGptp: INET Gptp + guards for lost gPTP messages. See RobustGptp.ned.
//
#include "inet/linklayer/common/InterfaceTag_m.h"
#include "inet/linklayer/ieee8021as/Gptp.h"
#include "inet/linklayer/ieee8021as/GptpPacket_m.h"

namespace carazone {

using namespace inet;

class RobustGptp : public Gptp
{
  protected:
    long ignoredFollowUps = 0;          // FollowUp whose Sync was lost
    long ignoredPdelayRespFollowUps = 0; // PdelayRespFollowUp whose PdelayResp was lost

    // Sync-starvation attack (03b/03c combined runs): while active, this node ignores the
    // Sync and FollowUp messages arriving on its slave port. It then neither synchronises nor
    // forwards Sync to its own master ports, so its whole sync subtree starves -- like cutting
    // the uplink, but the link stays up: FRER and all data traffic are untouched, and Pdelay
    // keeps running. Off by default (starveStart < 0).
    simtime_t starveStart, starveStop;
    long starvedMessages = 0;

    virtual void initialize(int stage) override
    {
        Gptp::initialize(stage);
        if (stage == INITSTAGE_LOCAL) {
            starveStart = par("starveStart");
            starveStop = par("starveStop");
        }
    }

    bool starving() const
    {
        simtime_t now = simTime();
        return starveStart >= 0 && now >= starveStart && (starveStop < 0 || now < starveStop);
    }

    virtual void handleMessage(cMessage *msg) override
    {
        if (!msg->isSelfMessage() && starving()) {
            if (auto packet = dynamic_cast<Packet *>(msg)) {
                auto interfaceInd = packet->findTag<InterfaceInd>();
                if (interfaceInd && interfaceInd->getInterfaceId() == slavePortId) {
                    auto type = packet->peekAtFront<GptpBase>()->getMessageType();
                    if (type == GPTPTYPE_SYNC || type == GPTPTYPE_FOLLOW_UP) {
                        EV_WARN << "Sync starvation: ignoring " << msg->getName() << EV_ENDL;
                        starvedMessages++;
                        syncReceiverProcess = SyncReceiverProcess();   // no half-finished exchange
                        delete msg;
                        return;
                    }
                }
            }
        }
        Gptp::handleMessage(msg);
    }

    // Sync lost on a link -> no stored Sync -> INET would dereference nullptr
    virtual void processFollowUp(Packet *packet, const GptpFollowUp *followUp) override
    {
        if (syncReceiverProcess.sync == nullptr) {
            EV_WARN << "Ignoring FollowUp: its Sync was lost" << EV_ENDL;
            ignoredFollowUps++;
            return;
        }
        Gptp::processFollowUp(packet, followUp);
    }

    // PdelayResp lost on a link -> computePropTime() would dereference nullptr
    virtual void processPdelayRespFollowUp(Packet *packet, const GptpPdelayRespFollowUp *pdelayRespFollowUp) override
    {
        auto it = pdelayMeasurementRequesterProcesses.find(slavePortId);
        if (it == pdelayMeasurementRequesterProcesses.end() || it->second.pdelayReq == nullptr || it->second.pdelayResp == nullptr) {
            EV_WARN << "Ignoring PdelayRespFollowUp: its PdelayResp (or request) was lost" << EV_ENDL;
            ignoredPdelayRespFollowUps++;
            return;
        }
        Gptp::processPdelayRespFollowUp(packet, pdelayRespFollowUp);
    }

    // a PdelayResp arriving without a pending request (request state reset) -> guard too
    virtual void processPdelayResp(Packet *packet, const GptpPdelayResp *pdelayResp) override
    {
        auto it = pdelayMeasurementRequesterProcesses.find(slavePortId);
        if (it == pdelayMeasurementRequesterProcesses.end() || it->second.pdelayReq == nullptr) {
            EV_WARN << "Ignoring PdelayResp: no pending PdelayReq" << EV_ENDL;
            return;
        }
        Gptp::processPdelayResp(packet, pdelayResp);
    }

    virtual void finish() override
    {
        ClockUserModuleBase::finish();
        recordScalar("ignoredFollowUps", ignoredFollowUps);
        recordScalar("ignoredPdelayRespFollowUps", ignoredPdelayRespFollowUps);
        recordScalar("starvedMessages", starvedMessages);
    }
};

Define_Module(RobustGptp);

} // namespace carazone
