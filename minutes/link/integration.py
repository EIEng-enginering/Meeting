"""Owner-thread integration adapter. No import-time server, no case DB SQL."""
from .server import WorkshopLink
from .. import edition

class WorkshopLinkController:
    def __init__(self): self.link=None
    @staticmethod
    def available(): return not edition.is_demo()
    def start_for_case(self,working_session,root,host,port,certfile,keyfile,*,synthetic_only=False,case_title=None,consent=None):
        if working_session is None: raise ValueError('Open a meeting first.')
        if not self.available(): raise RuntimeError('The phone link is unavailable.')
        self.stop()
        # Stage 3 Grok Rev A: optional case title shown on the phone's confirmation screen.
        title=case_title if case_title is not None else getattr(working_session,'case_title',None)
        consent=consent if consent is not None else getattr(working_session,'consent',None)
        link=WorkshopLink(working_session.case_id,root,title or 'Meeting',consent)
        link.start(host,port,certfile,keyfile,synthetic_only=synthetic_only)
        self.link=link; return link
    def stop(self):
        if self.link is not None:
            self.link.case_closed(); self.link=None
    def before_case_close_or_switch(self): self.stop()
