/* Full-precision inputs exported from the archived Python calibration. */
#include "cmdp.h"
int cmdp_load_calibration(unsigned fit, unsigned scene, cmdp_config *config, cmdp_scene *parameters) {
    if (!config || !parameters || fit > 2 || scene > 1) return CMDP_INVALID;
    static const cmdp_scene scenes[3][2] = {
        {
            {"static", 60, 0.81999999999999995, 2522.8658536585367, 38.5},
            {"dynamic", 180, 0.80999999999999994, 4035.4938271604942, 32.5},
        },
        {
            {"static", 60, 0.81428571428571428, 2500.7382209595494, 38.446505477183791},
            {"dynamic", 180, 0.80000000000000004, 4094.7646801270889, 32.446505477183791},
        },
        {
            {"static", 60, 0.82727272727272716, 2456.0018815078124, 38.380942001925625},
            {"dynamic", 180, 0.81818181818181812, 3953.8428800065244, 32.280942001925624},
        },
    };
    static const double offsets[3] = {350.4126206752743, 353.78270132630166, 356.72296337400877};
    cmdp_config_default(config);
    config->latency_offset_ms = offsets[fit];
    *parameters = scenes[fit][scene];
    return CMDP_OK;
}
