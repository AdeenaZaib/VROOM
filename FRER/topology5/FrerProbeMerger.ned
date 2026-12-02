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
// The same per-copy record is the input of the real-time C++ collector later.
//
import inet.protocolelement.redundancy.StreamMerger;
import inet.queueing.contract.IPacketFilter;

simple FrerProbeMerger extends StreamMerger like IPacketFilter
{
    parameters:
        @class(carazone::FrerProbeMerger);
        string interfaceTableModule;      // set by StreamRelayLayer
        string logFile = default("");     // "" = no CSV; one file is shared by all mergers of a run
}
