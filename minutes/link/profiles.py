"""Frozen proposed mode profiles. No AI calls or execution in Stage 1."""
MODES = {
    'A_RECORD_THEN_GENERATE': ('Record then generate',['AUDIO','TYPED_NOTE'],'END_OF_SESSION','AUTO_WRITE_DRAFT','OPTIMUM'),
    'B_LIVE_AUTOFILL': ('Live auto-fill',['AUDIO','TYPED_NOTE'],'ON_PAUSE','AUTO_WRITE_DRAFT','INTERACTIVE'),
    'C_LIVE_CONFIRM': ('Live suggest and confirm',['AUDIO','TYPED_NOTE'],'ON_PAUSE','PROPOSE_FOR_TAP','INTERACTIVE'),
    'D_REVIEW': ('Post-meeting review',['AUDIO','TYPED_NOTE','UPLOAD'],'ON_DEMAND','PROPOSE_FOR_BATCH_REVIEW','OPTIMUM'),
    'E_TYPED_NOTES': ('Typed notes',['TYPED_NOTE'],'ON_DEMAND','PROPOSE_FOR_TAP','INTERACTIVE'),
    'F_UPLOAD_AND_FILL': ('Upload and fill',['UPLOAD'],'ON_DEMAND','PROPOSE_FOR_BATCH_REVIEW','OPTIMUM'),
    'G_HYBRID': ('Hybrid',['AUDIO','TYPED_NOTE'],'ON_PAUSE','AUTO_WRITE_DRAFT','INTERACTIVE'),
}
KINDS=['NODE','HAZOP_ENTRY','CAUSE','CONSEQUENCE','SAFEGUARD_CLAIM','RECOMMENDATION','ACTION','PARKING_ITEM','PARTICIPANT_NOTE','HAZID_ENTRY','CUSTOM_ROW','LOPA_CANDIDATE']
def mode_profile(mid):
    name,inputs,trigger,write,model=MODES[mid]
    return {'schema':'eie.wlink.mode/1','id':mid,'name':name,'input':list(inputs),'extraction_trigger':{'type':trigger,'pause_seconds':8,'n_segments':12},'write_policy':write,'allow_ai_inferred':False,'kinds':list(KINDS),'review':{'pass_after_session':True,'require_quote':True},'budget':{'max_usd':5.0,'max_requests':300},'model_profile':model,'redaction':True,'consolidate_after_session':mid=='G_HYBRID'}
