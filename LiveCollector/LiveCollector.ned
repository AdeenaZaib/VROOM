//
// CARAZONE live collector (Task 33). Step 1: subscribe to the gPTP and FRER inputs and write
// them out raw, so they can be checked against the .vec / .frer.csv of the same run.
// Feature computation comes in the next steps. See LiveCollector/FEATURE_MAP.md.
//
// Lives in the LiveRing network (LiveRing.ned); select it with --network=LiveRing.
//
simple LiveCollector
{
    parameters:
        @class(carazone::LiveCollector);
        @display("i=block/cogwheel");
        // zone -> nodes (FEATURE_MAP section 2), "zone:node,node;zone:..."
        string zones = default("FL:lidarFL,radarFL,cameraFront,cameraMirrorL,steeringECU,brakeECU,ultrasonicFront,zcFL,swFL;FR:lidarFR,radarFR,cameraMirrorR,powertrainECU,ultrasonicFR,headlampECU,zcFR,swFR;RL:lidarRL,radarRL,ultrasonicRL,zcRL,swRL;RR:lidarRR,radarRR,cameraRear,v2xUnit,zcRR,swRR;C:infotainmentHU,instrumentCluster,cameraDriverMonitor,audioAmp,gnssReceiver,centralCompute,connectivityGateway,zcC,swC");
        string masterClockNode = default("masterClock");
        // raw dumps <resultdir>/<configname>-<iterationvarsf>#<repetition>.live_gptp.csv / .live_frer.csv
        bool writeRaw = default(true);

        // ---- windowing (FEATURE_MAP section 1) ----
        double window @unit(s) = default(0.25s);
        double step @unit(s) = default(0.125s);
        double outputFrom @unit(s) = default(1s);      // rows written from this window start on

        // ---- FRER (FEATURE_MAP section 5) ----
        // member -> zone/path, from frer_streams.json: "member:zone:short|long ..."
        string frerMembers = default("frerC_swFL:C:short frerC_swFR:C:long frerFL_swC:FL:short frerFL_swFR:FL:long frerFR_swC:FR:short frerFR_swFL:FR:long frerRL_swFL:RL:short frerRL_swRR:RL:long frerRR_swFR:RR:short frerRR_swRL:RR:long");
        double frerPeriod @unit(s) = default(1ms);      // stream period ("interval" in frer_streams.json)
        double frerGrace @unit(s) = default(1ms);       // close a FRER window at w1 + grace (= TIMEOUT)
        double frerFrameHorizon @unit(s) = default(1s); // keep a frame this long after its first copy
        // ---- D5 / D8 skew calibration and trend (FEATURE_MAP section 5b, zone_norm.py) ----
        double calibStart @unit(s) = default(1s);       // first calibration window start
        double scoreStart @unit(s) = default(3s);       // first scored window start
        double spreadFloorUs = default(0.1);            // minimum calib spread (us)
        double madScale = default(1.4826);
        double ewmaLambda = default(0.2);
        int sumN = default(8);
        // ---- gPTP (FEATURE_MAP section 4) ----
        double gptpStart @unit(s) = default(1s);        // first gPTP window start (WARMUP)
        // features: <resultdir>/<run>.live_gptp_features.csv
        // features: <resultdir>/<run>.live_frer_features.csv
        bool writeFeatures = default(true);
}
