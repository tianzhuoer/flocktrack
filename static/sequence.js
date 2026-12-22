// One sequence per target. A later manual anchor owns only the frames after it.
class Sequence {
  constructor() {
    this.anchors = new Map();
    this.results = new Map();
  }

  static needsReview(result) {
    return ['校验失败','点阵对不上','待人工确认'].includes(result?.status);
  }

  confirm(index, anchor) {
    const correction = Sequence.needsReview(this.results.get(index)) ||
      this.anchors.get(index)?.correction === true;
    // An interrupted run must never overwrite a newly confirmed anchor.
    if(this.pending){
      if(this.pending.index===index)this.pending=null;
      else for(const segment of this.pending.segments){
        const stop=segment.indexOf(index);
        if(stop>=0)segment.splice(stop);
      }
    }
    const first = this.anchors.size === 0;
    const backward = first || this.anchors.get(index)?.backward === true;
    this.anchors.set(index, {...anchor, backward, correction});
    this.results.set(index, {status:'锚点', ...anchor});
    return backward;
  }

  async propagate(index, anchor, length, match, changed) {
    this.confirm(index,anchor);
    const segments = [];
    // A correction fills the gap up to preserved work in either direction.
    // Ordinary forward re-tracking still replaces its own segment.
    const correction=this.anchors.get(index).correction;
    for (const step of [1,-1]) {
      const frames = [];
      for (let j=index+step; j>=0 && j<length && !this.anchors.has(j); j+=step) {
        if (step<0 || correction) {
          const prev=this.results.get(j);
          if (prev && ['成功','锚点'].includes(prev.status)) break;
        }
        if(!correction)this.results.delete(j);
        frames.push(j);
      }
      segments.push(frames);
    }
    const vision=anchor.seat?{frame:index,rect:anchor.rect.slice(),seat:anchor.seat.slice(),
      points:anchor.points?anchor.points.map(p=>p.slice()):null}:null;
    this.pending={index,segments,vision};
    await changed();
    await this.finish(match,changed);
  }

  restoreVision() {
    const anchor=this.anchors.get(this.pending.index);
    if (!anchor?.seat) { this.pending.vision=null; return; }
    this.pending.vision={frame:this.pending.index,rect:anchor.rect.slice(),seat:anchor.seat.slice(),
      points:anchor.points?anchor.points.map(p=>p.slice()):null};
  }

  applyOutcome(outcome, frames) {
    if (Array.isArray(outcome?.results)) {
      if (!outcome.results.length) { frames.length=0; return; }
      let lastStatus='成功';
      for (const result of outcome.results) {
        const frame=result.frame;
        const stored={...result};
        delete stored.frame;
        this.results.set(frame, stored);
        lastStatus=stored.status;
      }
      const lastFrame=outcome.results[outcome.results.length-1].frame;
      const at=frames.indexOf(lastFrame);
      frames.splice(0, at<0 ? outcome.results.length : at+1);
      if (outcome.reanchor && this.pending.vision) {
        this.pending.vision={frame:outcome.reanchor.frame, rect:outcome.reanchor.rect.slice(),
          seat:outcome.reanchor.seat.slice(), points:null};
      }
      if (outcome.halt || !['成功','模糊'].includes(lastStatus)) frames.length=0;
      return;
    }
    const j=frames[0];
    this.results.set(j, outcome);
    frames.shift();
    if (!['成功','模糊'].includes(outcome.status)) frames.length=0;
  }

  async finish(match,changed) {
    while (this.pending && this.pending.segments.length) {
      const frames=this.pending.segments[0];
      if (!frames.length) {
        this.pending.segments.shift();
        if (this.pending.segments.length) this.restoreVision();
        continue;
      }
      this.applyOutcome(await match(frames), frames);
      if (!frames.length) {
        this.pending.segments.shift();
        if (this.pending.segments.length) this.restoreVision();
      }
      await changed();
    }
    this.pending=null;
    await changed();
  }
}
