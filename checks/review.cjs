// Run with node checks/review.cjs. No RAW files or model calls.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const Sequence=vm.runInNewContext(fs.readFileSync(require.resolve('../static/sequence.js'),'utf8')+'\nSequence');
const anchor={rect:[0,0,100,80],seat:[20,25]};
const ok={status:'成功',download:'keep'};
async function check(){
  for(const status of ['校验失败','待人工确认','点阵对不上'])assert(Sequence.needsReview({status}));
  for(const status of ['不再连续','模糊','成功','锚点'])assert(!Sequence.needsReview({status}));
  for(const enter of [true,false]){
    const s=new Sequence();
    s.results=new Map([[0,ok],[2,ok],[4,{status:'待人工确认'}],[7,ok],[8,{status:'校验失败'}]]);
    if(enter)s.confirm(4,anchor);
    const calls=[];
    await s.propagate(4,anchor,9,async frames=>{
      calls.push(frames[0]);return {status:'成功'};
    },async()=>{});
    assert.deepEqual(calls,[5,6,3]);
    for(const i of [0,2,7])assert.equal(s.results.get(i),ok);
    assert.equal(s.results.get(4).status,'锚点');
    assert.equal(s.results.get(8).status,'校验失败');
    assert.equal(s.pending,null);
  }
  const s=new Sequence();
  s.results.set(2,{status:'点阵对不上'});
  s.results.set(5,ok);
  await assert.rejects(s.propagate(2,anchor,6,async()=>{throw Error('pause')},async()=>{}),/pause/);
  s.confirm(4,anchor);
  const calls=[];
  await s.finish(async frames=>{calls.push(frames[0]);return {status:'成功'}},async()=>{});
  assert.deepEqual(calls,[3,1,0]);
  assert.equal(s.results.get(4).status,'锚点');
  assert.equal(s.results.get(5),ok);
  console.log('Correction and resume PASS');
}
check().catch(e=>{console.error(e);process.exitCode=1});
