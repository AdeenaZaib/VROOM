//
// CARAZONE 03c -- INET Gptp that tolerates lost gPTP messages.
//
// INET's Gptp assumes no gPTP message is ever lost. With a bit error rate on the links
// (benign variability D in the FRER configs) a Sync or PdelayResp can be dropped, and the
// following FollowUp / PdelayRespFollowUp then dereferences a missing message and crashes
// (seen: inet::Gptp::processFollowUp, segfault at BER 1e-7). This subclass ignores such an
// incomplete exchange, as a real gPTP stack does, and counts it. Everything else is INET's code.
//
// Used only in the FRER configs:  **.gptp.typename = "RobustGptp"
//
// Also implements the gPTP-only Sync-starvation attack (combined runs): between starveStart and
// starveStop the node ignores Sync/FollowUp on its slave port, so it and its sync subtree starve,
// while the link (and FRER on it) stays up. Off by default.
//
import inet.linklayer.ieee8021as.Gptp;
import inet.linklayer.contract.IGptp;

module RobustGptp extends Gptp like IGptp
{
    parameters:
        @class(carazone::RobustGptp);
        double starveStart @unit(s) = default(-1s);   // < 0: no starvation
        double starveStop @unit(s) = default(-1s);    // < 0: until the end of the run
}
