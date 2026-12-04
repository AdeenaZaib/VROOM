//
// ZonalRingTopology + the live collector. Nothing else changes: same nodes, same names, so every
// ini pattern (*.swFL..., **.gptp...) applies unchanged. Run with --network=LiveRing.
//
network LiveRing extends ZonalRingTopology
{
    submodules:
        collector: LiveCollector { @display("p=100,100"); }
}
