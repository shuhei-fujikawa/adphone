"""Experimental first-copy sharing with fewer concurrent extra requests."""
import math

from mesh.mapnotice import NoticeRouter


class SpreadRouter(NoticeRouter):
    """Faster first invitations; sample passive listeners in a busy cell.

    The configured airtime and byte caps, 180 s intake window, one recipient
    per frame and the existing signed point + encrypted pull do not change.
    """
    windows = ((1.,3.),(14.,21.),(65.,92.))
    offer_gap = 11.
    pull_gap = 72.

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self._sample_after = -math.inf

    def _invite(self,key):
        if key in self.records:
            token = self.records[key][1][-4:]
            if sum(t==token for t in self._offer.values())>=3:
                self.stats["common_offer"] += 1
                return
        super()._invite(key)

    def _passive_delay(self):
        now = self.ctx.now()
        if now < self._sample_after:
            return None
        self._sample_after = now+18.
        count = len(self.peers)
        # This is a local estimate, not a globally coordinated election.
        if count>6 and self.ctx.random().random() >= 6./count:
            self.stats["skipped_fetch"] += 1
            return None
        return self.ctx.random().uniform(2.5,min(21.,9.+count*.5))


class ReachPilot(NoticeRouter):
    """Simulator only. Let a late first recipient invite one peer at a time.

    The age limit for signed directed reports and receipts is unchanged.
    Individual inventory offers can continue while the local map is fresh.
    A new report cannot restart a pending offer series.
    """
    windows = ((1.5,4.),(23.,39.),(101.,149.))
    max_offer_age = 780
    series_gap = 600.
    offer_gap = 18.
    pull_gap = 69.

    def _invite(self,key):
        if self.pending or self.held:
            return
        if key in self.records:
            token = self.records[key][1][-4:]
            if sum(t==token for t in self._offer.values())>=3:
                self.stats["common_offer"] += 1
                return
        super()._invite(key)

    def _passive_delay(self):
        # Pull while the 32 s neighbour observation is still usable. A
        # passive listener never pulls from more than one recent contact.
        return self.ctx.random().uniform(4., 23.)


class SustainPilot(NoticeRouter):
    """A bounded offer series, including a pending origin, for the holdout runs.

    Pending data still gets its normal timers. The first reminder is delayed
    beyond the earliest named transmission. Dense areas use a longer pull
    delay. Neither individual reports nor requests are broadcast.
    """
    windows = ((1.8,5.),(19.,34.),(58.,89.),(146.,189.))
    max_offer_age = 850
    series_gap = 900.
    offer_gap = 14.
    pull_gap = 56.

    def _invite(self,key):
        if self.held:
            return
        if key in self.records:
            token=self.records[key][1][-4:]
            recent=sum(t==token and n in self.peers and
                       self.ctx.now()-self.peers[n].heard<=45 for n,t in self._offer.items())
            if recent>=3:
                self.stats["common_offer"]+=1
                return
        super()._invite(key)

    def _passive_delay(self):
        if self._busy_area():
            return self.ctx.random().uniform(11.,29.)
        return self.ctx.random().uniform(3.5, 19.)
