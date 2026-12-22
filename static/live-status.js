// Publish only the summary needed by the local CLI. No images or credentials.
;(async function(){
  const badge=$('liveWindow');
  let tab=sessionStorage.getItem('flocktrack-tab') || newId();
  function newId(){return crypto.randomUUID().replaceAll('-','').slice(0,12)}
  function snapshotView(){
    const counts=Object.create(null);
    let found=0,review=0;
    for(const r of sequence.results.values()){
      counts[r.status]=(counts[r.status]||0)+1;
      if(r.present===true)found++;
      if(needsReview(r))review++;
    }
    const selected=$('frames').value;
    const current=selected===''?null:Number(selected);
    const pending=sequence.pending;
    return {
      tab,visible:!document.hidden,
      selected:current===null?null:{name:frameOptions[current].dataset.name,
        position:current+1,date:captureDates[current],rating:ratings[current],
        status:sequence.results.get(current)?.status||null},
      target:ready?active:null,species:current===null?'':speciesCaption(current),
      starred:ratings.filter(n=>n>0).length,filtered:$('frames').length,
      date:$('dateFilter').value,rating:$('starFilter').value,
      mode:trackingMode(),agent:vision.agent,model:vision.model,
      tracking,busy,processing:tracking?processingFrames.map(i=>frameOptions[i]?.dataset.name):[],
      remaining:pending?.segments.reduce((sum,part)=>sum+part.length,0)||0,
      counts,found,review,dirty:dirty||!!saving,conflict
    };
  }
  function reviewPage(cmd){
    if(cmd.target!==active)throw Error('当前目标已切换，请重新查询');
    return reviewFrames().slice(cmd.offset,cmd.offset+20).map((i,n)=>{
      const item=reviewInfo(i);
      return {...item,number:cmd.offset+n+1,reason:item.reason.slice(0,120)};
    });
  }
  async function browse(cmd){
    if(cmd.expires*1000<Date.now()||cmd.batch!==batch)throw Error('指令已过期或目录已变化');
    if(!ready||busy&&!tracking||conflict||document.querySelector('dialog[open]')||start||editing||marking)
      throw Error('请先完成当前编辑、关闭弹窗或处理保存冲突');
    if(cmd.review!=null){
      if(cmd.target!==active)throw Error('当前目标已切换，请重新查询');
      const ids=reviewFrames(),key=cmd.review;
      const i=key==='next'?nextReview():key==='prev'?nextReview(-1):
        /^\d+$/.test(key)?ids[Number(key)-1]:ids.find(i=>frameOptions[i].dataset.name===key);
      if(i===undefined)throw Error('当前目标共 '+ids.length+' 张待复核，请核对序号或文件名');
      await openReview(i);
      return [];
    }
    const menu=$('frames'),dateMenu=$('dateFilter'),stars=$('starFilter');
    const day=cmd.day??(cmd.clear?'all':dateMenu.value);
    const rating=cmd.stars??(cmd.clear?'all':stars.value);
    const indices=frameOptions.map((_,i)=>i).filter(i=>matchesFilters(i,day,rating));
    const current=menu.value===''?-1:Number(menu.value);
    const previous=current<0?lastFrame:current;
    let next=indices.includes(previous)?previous:indices[0];
    if(cmd.photo!==null){
      const exact=frameOptions.findIndex(o=>o.dataset.name===cmd.photo);
      const candidates=exact>=0?[exact]:frameOptions.flatMap((o,i)=>
        o.dataset.name.toLowerCase()===cmd.photo.toLowerCase()?[i]:[]);
      if(candidates.length!==1)throw Error('当前目录中没有唯一匹配的照片，请核对完整文件名');
      next=candidates[0];
      if(!indices.includes(next))throw Error('照片不符合当前筛选条件，可用 --clear --photo 文件名 定位');
    }else if(cmd.nth!==null){
      next=indices[cmd.nth-1];
      if(next===undefined)throw Error('筛选结果共 '+indices.length+' 张，指定序号超出范围');
    }else if(cmd.step){
      next=cmd.step>0?indices.find(i=>i>current):indices.slice().reverse().find(i=>i<current);
      if(next===undefined)throw Error(cmd.step>0?'没有下一张符合条件的照片':'没有上一张符合条件的照片');
    }
    const changed=day!==dateMenu.value||rating!==stars.value;
    if(changed){
      if(!Array.from(dateMenu.options).some(o=>o.value===day))
        dateMenu.add(new Option(day==='unknown'?'日期未知':day,day));
      dateMenu.value=day;
      stars.value=rating;
      filterFrames(false);
    }
    if(next!==undefined)menu.value=String(next);
    if((next??-1)!==current){
      const loading=load();
      const expected=revision;
      save();
      await loading;
      if(revision!==expected)throw Error('浏览期间照片已切换，请重新查询');
      if(next!==undefined&&!im)throw Error('已定位文件，但照片读取失败');
    }else if(changed){
      refresh();controls();
      if(next!==undefined)$('strip').children[next].scrollIntoView({inline:'nearest',block:'nearest'});
    }
    if(day!==dateMenu.value||rating!==stars.value)throw Error('筛选条件已变化，请重新查询');
    return cmd.matches?indices.slice(cmd.offset,cmd.offset+100):[];
  }
  async function exportChat(cmd){
    const cancel=cmd.exportAction==='cancel';
    if(!cancel && (cmd.target!==active||cmd.batch!==batch||!ready||busy||conflict||start||editing||marking||document.querySelector('dialog[open]')))
      throw Error('目标已更改或工作区忙，请完成操作后重新预览');
    if(!cancel){busy=true;controls()}
    try{
      const items=cancel?[]:collectExportItems(true);
      const response=await workspaceFetch('/export-chat',{method:'POST',
        headers:{'Content-Type':'application/json'},body:JSON.stringify({ticket:cmd.ticket,items})});
      const result=await response.json();
      if(!response.ok)throw Error(result.error);
      if(result.preview)tell('预计导出 '+result.count+' 张 JPG，请在对话中确认目录和命名。');
      else if(result.cancelled)tell('已取消导出。');
      else tell('已导出 '+result.count+' 张 JPG 到 '+result.path);
      return result;
    }finally{
      if(!cancel){busy=false;controls()}
    }
  }
  async function publishTab(){
    sessionStorage.setItem('flocktrack-tab',tab);
    let last='',sent=0,sending=false,closed=false,receipt=null;
    async function publish(){
      if(!batch||sending||closed)return;
      const body=JSON.stringify(snapshotView());
      const poll=!receipt&&body===last&&Date.now()-sent<10000;
      const payload=poll?{tab,poll:true}:{...JSON.parse(body),receipt};
      sending=true;
      try{
        const response=await workspaceFetch('/live-status',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
        if(!response.ok)throw Error();
        if(!poll){last=body;sent=Date.now()}
        receipt=null;
        badge.textContent='窗口 '+tab;
        const {command}=await response.json();
        if(command&&!closed){
          try{
            receipt=command.exportAction?{ticket:command.ticket,exportResult:await exportChat(command)}
              :command.reviews?{ticket:command.ticket,reviews:reviewPage(command)}
              :{ticket:command.ticket,indices:await browse(command)};
          }
          catch(e){receipt={ticket:command.ticket,error:e.message}}
          if(!closed)setTimeout(publish,0);
        }
      }catch{badge.textContent='窗口状态暂不可用'}
      finally{sending=false}
    }
    const timer=setInterval(publish,1000);
    document.addEventListener('visibilitychange',publish);
    window.addEventListener('pagehide',()=>{
      closed=true;
      clearInterval(timer);
      document.removeEventListener('visibilitychange',publish);
      navigator.sendBeacon(workspaceUrl('/live-status'),new Blob([JSON.stringify({tab,closed:true})],{type:'application/json'}));
    },{once:true});
    publish();
    return new Promise(resolve=>window.addEventListener('pagehide',resolve,{once:true}));
  }
  // A duplicated browser tab can inherit sessionStorage. Give it a new identity.
  function connect(){
    if(!navigator.locks)return publishTab();
    return navigator.locks.request('flocktrack-'+tab,{ifAvailable:true},lock=>{
      if(lock)return publishTab();
      tab=newId();
      return connect();
    });
  }
  window.addEventListener('pageshow',e=>{if(e.persisted)connect()});
  await connect();
})();
