const dialog=$('idDialog'), slider=$('idSize');
const PLACE_KEY='flock-crop-place';
let sourceKey,sourceSeat,sourceFrame=0,previewRevision=0,reviewedId=null,timer;
let places=[],chosen=null,placeMatches=[],placeActive=0,placeMoved=false;
function token(){
  const value=$('jwt').value.trim();
  if(!value.startsWith('{'))return value;
  try{return JSON.parse(value).api_token??''}catch{return ''}
}
function authStatus(){
  const jwt=token();
  if(!jwt)return '未登录';
  try{
    const body=JSON.parse(atob(jwt.split('.')[1].replace(/-/g,'+').replace(/_/g,'/')));
    return body.exp*1000<Date.now()?'令牌已过期，请重新登录':'已填写令牌，发送时验证';
  }catch{return '请粘贴完整 JWT 或令牌页 JSON'}
}
const JWT_BOX='flock-crop-jwt';
const jwtBox=$('jwt');
let jwtPaste=false;
function restoreJwt(){
  const kept=localStorage.getItem(JWT_BOX);
  if(kept&&!jwtBox.value)jwtBox.value=kept;
  $('authState').textContent=authStatus();
}
restoreJwt();
jwtBox.onpaste=()=>{jwtPaste=true};
jwtBox.oninput=()=>{
  $('authState').textContent=authStatus();
  if(!jwtPaste)return;
  jwtPaste=false;
  if(jwtBox.value.trim())localStorage.setItem(JWT_BOX,jwtBox.value);
};
setTimeout(restoreJwt,0);
async function idRequest(path,data,headers={}){
  const response=await workspaceFetch('/identification/'+path,{method:'POST',headers:{'Content-Type':'application/json',...headers},body:JSON.stringify(data)});
  const value=await response.json();
  if(!response.ok)throw Error(value.error??'请求失败');
  return value;
}
function deg(lat,lng){
  const ns=lat>=0?'N':'S',ew=lng>=0?'E':'W';
  return Math.abs(lat).toFixed(4)+'°'+ns+'，'+Math.abs(lng).toFixed(4)+'°'+ew;
}
function placeKeys(p){return [p.py,p.ini,...(p.alias??[])]}
function placeQuery(){
  const raw=$('place').value.trim();
  if(chosen&&raw===chosen.name)return '';
  return raw.toLowerCase();
}
function matchPlace(p,q){
  if(!q)return true;
  if(p.name.toLowerCase().includes(q))return true;
  return placeKeys(p).some(k=>k.startsWith(q));
}
function placeRank(p,q){
  if(p.ini===q||p.name.toLowerCase()===q||p.py===q)return 0;
  if(p.ini.startsWith(q)||(p.alias??[]).some(a=>a===q))return 1;
  if(p.py.startsWith(q)||(p.alias??[]).some(a=>a.startsWith(q)))return 2;
  return 3;
}
function paintPlaces(){
  const list=$('placeList'),q=placeQuery();
  placeMatches=places.filter(p=>matchPlace(p,q));
  if(q)placeMatches.sort((a,b)=>placeRank(a,q)-placeRank(b,q)||places.indexOf(a)-places.indexOf(b));
  if(placeActive>=placeMatches.length)placeActive=0;
  list.replaceChildren();
  if(!placeMatches.length){
    const li=document.createElement('li');li.textContent='没有这个省份';list.append(li);
  }
  placeMatches.forEach((p,i)=>{
    const li=document.createElement('li'),btn=document.createElement('button');
    btn.type='button';btn.setAttribute('role','option');btn.setAttribute('aria-selected',i===placeActive?'true':'false');
    const hint=document.createElement('small');hint.textContent=p.ini;
    btn.append(document.createTextNode(p.name+' · '+p.capital),hint);
    btn.onmousedown=e=>e.preventDefault();
    btn.onclick=()=>applyPlace(p);
    li.append(btn);list.append(li);
  });
  list.hidden=false;$('place').setAttribute('aria-expanded','true');
  list.querySelector('[aria-selected=true]')?.scrollIntoView({block:'nearest'});
}
function applyPlace(p){
  chosen=p;
  if(p)sessionStorage.setItem(PLACE_KEY,p.name);else sessionStorage.removeItem(PLACE_KEY);
  $('place').value=p?p.name:'';
  $('placeList').hidden=true;$('place').setAttribute('aria-expanded','false');
  queuePreview();
}
async function loadPlaces(){
  const response=await workspaceFetch('/identification/places');
  if(!response.ok)throw Error('省份列表没有载入');
  places=(await response.json()).places??[];
  const saved=sessionStorage.getItem(PLACE_KEY);
  chosen=places.find(p=>p.name===saved)??null;
}
let choiceList=null,pickedName=null;
function choiceLabel(choice){return (choice.zh||'暂无中文名')+' · '+choice.name}
function choices(list,pick){
  if(list!==undefined){choiceList=list;pickedName=pick??null}
  $('choices').replaceChildren();
  for(const choice of choiceList??[]){
    const li=document.createElement('li'),btn=document.createElement('button');
    btn.type='button';btn.textContent=choiceLabel(choice);
    const on=pickedName===choice.name;
    btn.setAttribute('aria-pressed',on?'true':'false');
    btn.onclick=()=>chooseSpecies(choice);
    li.append(btn);$('choices').append(li);
    if(on)btn.scrollIntoView({block:'nearest'});
  }
}
function pickedStatus(fallback){
  const choice=(choiceList??[]).find(item=>item.name===pickedName);
  return choice?'已选：'+choiceLabel(choice):fallback;
}
async function chooseSpecies(choice){
  if(!reviewedId)return;
  const rev=previewRevision;
  try{
    const data=await idRequest('pick',{id:reviewedId,name:choice.name});
    if(rev!==previewRevision)return;
    pickedName=data.choice.name;
    choices();
    rememberSpecies(sourceFrame,data.choice);
    $('idStatus').textContent='已选：'+choiceLabel(data.choice);
  }catch(e){if(rev===previewRevision)$('idStatus').textContent=e.message}
}
async function updatePreview(rev){
  try{
    const body={key:sourceKey,seat:sourceSeat,size:+slider.value};
    if(chosen)body.place=chosen.name;
    const p=await idRequest('preview',body);
    if(rev!==previewRevision||!dialog.open)return;
    const image=$('idImage');
    image.src='data:image/jpeg;base64,'+p.jpeg;
    await image.decode();
    if(rev!==previewRevision||!dialog.open)return;
    reviewedId=p.id;
    const gps=p.locationSource==='exif';
    $('placeBox').hidden=gps;
    if(!gps&&document.activeElement!==$('place'))$('place').value=p.place&&chosen?chosen.name:'';
    if(gps)$('placeNote').textContent='';
    else if(p.locationSource==='manual'&&chosen){
      const at=chosen.capital===chosen.name?chosen.name:chosen.name+' · '+chosen.capital;
      $('placeNote').textContent='按'+at+'定位：'+deg(p.metadata.lat,p.metadata.lng);
    }else $('placeNote').textContent='原图没有经纬度。输入拼音首字母，如 zj、sh，回车选定。删空后回车则不附带位置。';
    const where=gps?'含拍摄经纬度':p.locationSource==='manual'&&chosen?'按'+(chosen.capital===chosen.name?chosen.name:chosen.name+'省会'+chosen.capital)+'定位':'未附带经纬度';
    $('idDetails').textContent=[p.width+' × '+p.height+' 像素',p.metadata.observed_on,where].filter(Boolean).join(' · ');
    choices(p.choices,p.pick);
    const picked=(p.choices||[]).find(item=>item.name===p.pick);
    if(picked)rememberSpecies(sourceFrame,picked);
    $('idStatus').textContent=pickedStatus(p.choices===null?'预览仅在本机生成。':p.choices.length?'已读取这张截图的建议。点一条选定。':'这张截图暂无建议。');
    $('sendId').disabled=p.choices!==null;
  }catch(e){if(rev===previewRevision)$('idStatus').textContent=e.message}
}
function queuePreview(){
  const rev=++previewRevision;reviewedId=null;$('sendId').disabled=true;
  $('idStatus').textContent='正在生成预览…';choices(null);clearTimeout(timer);
  timer=setTimeout(()=>updatePreview(rev),80);
}
$('place').onfocus=()=>{$('place').select();placeMoved=false;placeActive=0;paintPlaces()};
$('place').oninput=()=>{placeMoved=true;placeActive=0;paintPlaces()};
$('place').onblur=()=>setTimeout(()=>{
  if($('placeList').contains(document.activeElement))return;
  $('placeList').hidden=true;$('place').setAttribute('aria-expanded','false');
  if(document.activeElement!==$('place'))$('place').value=chosen?chosen.name:'';
},0);
$('place').onkeydown=e=>{
  if(e.isComposing||e.keyCode===229)return;
  if(e.key==='ArrowDown'||e.key==='ArrowUp'){
    e.preventDefault();
    if($('placeList').hidden){paintPlaces();return}
    if(!placeMatches.length)return;
    placeMoved=true;
    placeActive=(placeActive+(e.key==='ArrowDown'?1:-1)+placeMatches.length)%placeMatches.length;
    paintPlaces();
  }else if(e.key==='Enter'){
    e.preventDefault();
    const typed=$('place').value.trim();
    if(!typed){applyPlace(null);return}
    if(chosen&&typed===chosen.name&&!placeMoved){
      $('placeList').hidden=true;$('place').setAttribute('aria-expanded','false');return;
    }
    if($('placeList').hidden)paintPlaces();
    if(placeMatches[placeActive])applyPlace(placeMatches[placeActive]);
  }else if(e.key==='Escape'){
    $('placeList').hidden=true;$('place').setAttribute('aria-expanded','false');
    $('place').value=chosen?chosen.name:'';
  }
};
loadPlaces().catch(()=>{});
$('identify').onclick=()=>run(async()=>{
  if(!places.length)await loadPlaces();
  const r=currentResult();
  const keyUrl=rect?(await api({action:'manual-export'})).download:r.download;
  sourceFrame=+$('frames').value;
  sourceKey=keyUrl.split('/').pop();
  sourceSeat=rect?(seat?[rect[0]+seat[0],rect[1]+seat[1]]:null):(r.present?r.seat:null);
  const width=rect?rect[2]:r.cropBox[2]-r.cropBox[0],height=rect?rect[3]:r.cropBox[3]-r.cropBox[1];
  slider.min=Math.min(16,width,height);slider.max=Math.max(width,height);
  slider.value=Math.min(128,width,height);
  $('sizeLabel').hidden=!sourceSeat;
  $('idImage').removeAttribute('src');dialog.showModal();queuePreview();
});
slider.oninput=queuePreview;
$('sendId').onclick=async()=>{
  if(!reviewedId)return;
  const rev=previewRevision;
  if(!token()){ $('idStatus').textContent='请关闭预览，在右侧「账号」中登录并填写 JWT。';return}
  $('sendId').disabled=true;slider.disabled=true;$('idStatus').textContent='正在向 iNaturalist 请求建议…';
  try{
    const data=await idRequest('suggest',{id:reviewedId},{Authorization:token()});
    if(rev!==previewRevision)return;
    choices(data.choices,data.pick);
    const picked=(data.choices||[]).find(item=>item.name===data.pick);
    if(picked)rememberSpecies(sourceFrame,picked);
    $('idStatus').textContent=pickedStatus(data.choices.length?'物种建议，供人工确认。点一条选定。':'暂无物种建议。');
  }catch(e){if(rev===previewRevision){$('idStatus').textContent=e.message;$('sendId').disabled=false}}
  finally{slider.disabled=false}
};
$('closeId').onclick=()=>dialog.close();
dialog.onclose=()=>{previewRevision++;reviewedId=null;clearTimeout(timer)};
