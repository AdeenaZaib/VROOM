//
// CARAZONE live collector (Task 32) -- payload of the FrerProbeMerger signals.
//
// One object per member copy at a merge switch, emitted next to each CSV row:
//   signal "frerCopy"  : event = ACCEPTED | DISCARDED   (observable -> feature input)
//   signal "frerTruth" : event = SUPPRESSED | DELAYED   (attack ground truth -> labels/latency only)
// Emitted on the stack: a listener must copy what it needs and must not keep the pointer.
// Zone and path are NOT in here: the collector maps member -> (zone, short/long) with
// frer_streams.json, the same table the offline extractor uses.
//
#ifndef __CARAZONE_FRERCOPYEVENT_H
#define __CARAZONE_FRERCOPYEVENT_H

#include <string>
#include <omnetpp.h>

namespace carazone {

class FrerCopyEvent : public omnetpp::cObject
{
  public:
    enum Event { ACCEPTED, DISCARDED, SUPPRESSED, DELAYED };

    omnetpp::simtime_t time;   // simTime() when the copy reaches elimination (= CSV "time")
    std::string node;          // merge switch, e.g. "swRR"         (= CSV "node")
    std::string stream;        // e.g. "frerRR"                     (= CSV "stream")
    std::string member;        // e.g. "frerRR_swRL"                (= CSV "member")
    long seq = -1;             // 802.1CB sequence number, -1 if missing (= CSV "seq")
    Event event = ACCEPTED;    //                                   (= CSV "event")

    static const char *eventName(Event e)
    {
        switch (e) {
            case ACCEPTED: return "accepted";
            case DISCARDED: return "discarded";
            case SUPPRESSED: return "suppressed";
            case DELAYED: return "delayed";
        }
        return "?";
    }
};

} // namespace carazone

#endif
