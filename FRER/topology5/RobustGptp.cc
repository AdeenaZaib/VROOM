//
// CARAZONE 03c -- RobustGptp: INET Gptp + guards for lost gPTP messages. See RobustGptp.ned.
//
#include "inet/linklayer/ieee8021as/Gptp.h"

namespace carazone {

using namespace inet;

class RobustGptp : public Gptp
{
  protected:
    long ignoredFollowUps = 0;          // FollowUp whose Sync was lost
    long ignoredPdelayRespFollowUps = 0; // PdelayRespFollowUp whose PdelayResp was lost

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
    }
};

Define_Module(RobustGptp);

} // namespace carazone
