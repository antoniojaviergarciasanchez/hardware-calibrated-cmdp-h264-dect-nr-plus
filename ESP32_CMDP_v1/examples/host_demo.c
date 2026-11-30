#include "cmdp.h"
#include <stdio.h>
#include <stdlib.h>

/* Host functional demonstration, not an ESP timing benchmark. */
int main(int argc, char **argv) {
    unsigned horizon=argc>1?(unsigned)atoi(argv[1]):1;
    unsigned fit=argc>2?(unsigned)atoi(argv[2]):0;
    unsigned scene_id=argc>3?(unsigned)atoi(argv[3]):0;
    bool extended=argc>4?atoi(argv[4])==434:false;
    if (horizon<1 || horizon>3 || fit>2 || scene_id>1) return 2;
    cmdp_action catalog[CMDP_MAX_ACTIONS];
    size_t count=cmdp_catalog(catalog,CMDP_MAX_ACTIONS,extended);
    cmdp_config cfg;cmdp_scene scene;
    if(cmdp_load_calibration(fit,scene_id,&cfg,&scene)!=CMDP_OK) return 2;
    cmdp_state state;cmdp_state_init(&state);
    cmdp_action previous=cmdp_baseline_action();
    printf("window,action_id,bitrate_kbps,fps,gop,aggregation,mode,evaluations,fallback,decoded_images,latency_ms,psnr_y_db\n");
    int rc=0;
    for(unsigned k=0;k<12;k++) {
        cmdp_plan_result plan;
        unsigned depth=horizon<12-k?horizon:12-k;
        int status=cmdp_plan(&state,&previous,catalog,count,&scene,&cfg,scene.duration_s/12,depth,8,cmdp_evaluation_bound(count,3,8),&plan,NULL);
        if(status!=CMDP_OK && status!=CMDP_NO_FEASIBLE) {fprintf(stderr,"planner error %d\n",status);rc=1;break;}
        bool fallback=status==CMDP_NO_FEASIBLE;
        cmdp_action selected=fallback?cmdp_fallback_action():catalog[plan.path[0]];
        cmdp_state next;cmdp_state_init(&next);cmdp_outcome out;
        status=cmdp_transition(&state,&selected,&scene,&cfg,scene.duration_s/12,true,&next,&out,NULL);
        if(status!=CMDP_OK){fprintf(stderr,"transition error %d\n",status);rc=1;break;}
        printf("%u,%d,%d,%d,%d,%d,%d,%zu,%d,%d,%.12g,%.12g\n",k+1,fallback?-1:(int)plan.path[0],selected.bitrate_kbps,selected.frame_rate_fps,selected.gop_images,selected.aggregation_records,selected.recovery_mode,plan.transition_evaluations,fallback,out.decoded_images,out.latency_ms,out.psnr_y_db);
        cmdp_state_free(&state,NULL);state=next;previous=selected;
    }
    cmdp_state_free(&state,NULL);return rc;
}
