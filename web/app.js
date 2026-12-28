import * as THREE from 'three';
import { GLTFLoader } from './vendor/GLTFLoader.js';
import { OrbitControls } from './vendor/OrbitControls.js';

const $=id=>document.getElementById(id), r3=v=>Math.round(v*1000)/1000;
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const state={layout:{emitters:{}},selected:null,markers:new Map(),schema:null,flightOverrides:{},
  modelRoot:null,modelTransform:{scale:1,rot:[0,0,0],offset:[0,0,0]},
  referenceRoot:null,referenceVisible:true,referenceOpacity:.18,referenceCandidates:[],referenceMaterial:null,referenceName:null,
  aircraftId:null,presetInfo:null,allEmitters:[],effectCandidates:[],loadedFile:null,buildId:null,deployId:null,
  gameDir:null,modelFileName:null,modelBytes:null,restoredTransformPending:false,pendingRestore:null,touchdownPositions:{L:null,R:null,C:null},touchdownHandles:new Map(),touchdownVisible:false,touchdownFitOnce:false,
  dmVolumes:[],dmPreviewVisible:true,dmSizeDrafts:{},dmGeneratedSizes:{},dmCenterDrafts:{},dmGeneratedCenters:{},dmGeneratedVolumes:[],dmSelected:null,dmSizesDirty:false,dmFromSnapshot:false,flightAppliedSignature:null,flightAppliedTarget:null};
const toT=p=>new THREE.Vector3(p[0],p[2],-p[1]), toWT=v=>[r3(v.x),r3(-v.z),r3(v.y)];

// Dynamic, data-driven emitter legend. Every node in the current layout gets a visible category.
function category(name){
  const C=(key,label,color)=>({key,label,color});
  if(/^aim_9/.test(name)) return C('aim9','AIM-9 空空导弹','#ff5f82');
  if(/^aim_120/.test(name)) return C('aim120','AIM-120 空空导弹','#ffa64f');
  if(/^aim_7e/.test(name)) return C('aim7','AIM-7 / 抛射挂点','#b485ff');
  if(/^aim_/.test(name)) return C('aim_other','其他 AIM 挂点','#f472b6');
  if(/^jet_flame/.test(name)) return C('flame','尾焰 jet_flame','#48ddff');
  if(/^emtr_exhaust/.test(name)) return C('exhaust','排气 emtr_exhaust','#66aaff');
  if(/^us_\d+gal|^fuel_tank|drop_tank|_tank_/.test(name)) return C('tank','副油箱','#ffe066');
  if(/^emtr_flare|flare|countermeasure/.test(name)) return C('counter','干扰弹/对抗措施','#f59e0b');
  if(/^gun|^cannon|^optic\d/.test(name)) return C('gun','机炮/瞄准','#fb7185');
  if(/^gbu|^bomb|^mer_|^bru_|^cbu_|^250lb|^500lb|^us_\d+lb|^mk_/.test(name)) return C('bomb','炸弹/挂架','#f97316');
  if(/^agm|^atgm|^us_agm|^maverick|^lau_88|^us_lau/.test(name)) return C('agm','空对地武器','#d97706');
  if(/^ter_lau|^rocket|^apkws|^hydra/.test(name)) return C('rocket','火箭弹/发射巢','#c084fc');
  if(/pod|targeting/.test(name)) return C('pod','吊舱','#22d3ee');
  const pref=name.replace(/_\d+$/,''); const cols=['#93c5fd','#86efac','#f9a8d4','#fcd34d','#c4b5fd','#67e8f9']; let h=0;
  for(const ch of pref)h=(h*31+ch.charCodeAt(0))>>>0;
  return C('custom_'+pref,'其他 · '+pref,cols[h%cols.length]);
}

// ───────────── 3D viewer ─────────────
const canvas=$('scene'),renderer=new THREE.WebGLRenderer({canvas,antialias:true,alpha:true});
renderer.setPixelRatio(Math.min(devicePixelRatio||1,2)); renderer.outputColorSpace=THREE.SRGBColorSpace;
renderer.toneMapping=THREE.ACESFilmicToneMapping; renderer.toneMappingExposure=1.15;
const scene=new THREE.Scene(),camera=new THREE.PerspectiveCamera(42,1,.02,3000); camera.position.set(12,7,15);
const controls=new OrbitControls(camera,canvas); controls.enableDamping=true; controls.dampingFactor=.08; controls.target.set(0,.5,0); controls.update();
scene.add(new THREE.HemisphereLight(0xdcecff,0x28304a,2.1));
const keyLight=new THREE.DirectionalLight(0xfff1dd,2.6); keyLight.position.set(7,12,9); scene.add(keyLight);
const rimLight=new THREE.DirectionalLight(0x77bfff,2); rimLight.position.set(-10,4,-8); scene.add(rimLight);
const grid=new THREE.GridHelper(24,24,0x4a668c,0x243552); grid.position.y=-3.76; scene.add(grid);
const markerGroup=new THREE.Group(); scene.add(markerGroup);
const dmPreviewGroup=new THREE.Group(); dmPreviewGroup.name='dm-collision-preview'; scene.add(dmPreviewGroup);
const touchdownGroup=new THREE.Group(); touchdownGroup.visible=false; scene.add(touchdownGroup);
const sphereGeo=new THREE.SphereGeometry(.145,20,14),raycaster=new THREE.Raycaster(),pointer=new THREE.Vector2(),dragPlane=new THREE.Plane(); let dragging=null;

// Positive editor directions: +X forward (red), +Y left (green), +Z up (blue).
function addPositiveAxis(dir,color,label){
  const d=new THREE.Vector3(...dir), arrow=new THREE.ArrowHelper(d,new THREE.Vector3(),2.3,color,.28,.15);
  arrow.line.material.depthTest=false; arrow.cone.material.depthTest=false; arrow.line.renderOrder=1000; arrow.cone.renderOrder=1000; scene.add(arrow);
  const c=document.createElement('canvas'); c.width=320; c.height=72; const g=c.getContext('2d');
  g.font='bold 38px "Microsoft YaHei",Arial'; g.textAlign='center'; g.textBaseline='middle';
  g.fillStyle='#08111f'; g.fillRect(0,0,c.width,c.height); g.fillStyle=color; g.fillText(label,c.width/2,c.height/2+2);
  const tex=new THREE.CanvasTexture(c); tex.colorSpace=THREE.SRGBColorSpace;
  const sp=new THREE.Sprite(new THREE.SpriteMaterial({map:tex,transparent:true,depthTest:false}));
  sp.scale.set(2.15,.48,1); sp.position.copy(d.clone().normalize().multiplyScalar(2.92)); sp.renderOrder=1001; scene.add(sp);
}
addPositiveAxis([1,0,0],'#ff647c','+X 前');
addPositiveAxis([0,0,-1],'#6ee7a0','+Y 左');
addPositiveAxis([0,1,0],'#58c4ff','+Z 上');

function updateSize(){const w=canvas.clientWidth,h=canvas.clientHeight;if(!w||!h)return;renderer.setSize(w,h,false);camera.aspect=w/h;camera.updateProjectionMatrix();}
new ResizeObserver(updateSize).observe(canvas); updateSize(); (function loop(){requestAnimationFrame(loop);controls.update();renderer.render(scene,camera);})();
function setStatus(t,k=''){$('viewStatus').textContent=t;$('glStatus').className='statusdot '+k;}
function fitView(){const box=new THREE.Box3();if(state.modelRoot)box.expandByObject(state.modelRoot);if(state.referenceRoot)box.expandByObject(state.referenceRoot);for(const m of state.markers.values())box.expandByPoint(m.group.position);for(const m of state.touchdownHandles.values())if(m.group.visible)box.expandByPoint(m.group.position);if(box.isEmpty())box.set(new THREE.Vector3(-4,-3,-4),new THREE.Vector3(4,4,4));const c=box.getCenter(new THREE.Vector3()),s=box.getSize(new THREE.Vector3()),d=Math.max(s.length()*1.08,4);camera.position.copy(c).add(new THREE.Vector3(.62,.42,.9).normalize().multiplyScalar(d));camera.near=Math.max(.01,d/2000);camera.far=Math.max(200,d*30);camera.updateProjectionMatrix();controls.target.copy(c);controls.update();}
function setLoading(on,t='正在载入模型…'){$('loading').classList.toggle('show',on);$('loading').querySelector('b').textContent=t;}

// ───────────── Imported model + free preview transform ─────────────
function applyModelTransform(){
  const root=state.modelRoot;if(!root)return;const t=state.modelTransform;
  const q=(axis,deg)=>new THREE.Quaternion().setFromAxisAngle(axis,THREE.MathUtils.degToRad(deg));
  // Rotations are specified in editor axes: +X forward (red), +Y left (green), +Z up (blue).
  const qx=q(new THREE.Vector3(1,0,0),t.rot[0]);
  const qy=q(new THREE.Vector3(0,0,-1),t.rot[1]);
  const qz=q(new THREE.Vector3(0,1,0),t.rot[2]);
  root.quaternion.copy(qz).multiply(qy).multiply(qx);
  root.position.copy(toT(t.offset)); root.scale.setScalar(t.scale); root.updateMatrixWorld(true);
}
function loadTransformFields(){const t=state.modelTransform;$('modelScale').value=t.scale;['X','Y','Z'].forEach((a,i)=>{$('modelOff'+a).value=t.offset[i];$('modelRot'+a).value=t.rot[i];});}
function bindTransformField(id,fn){$(id).addEventListener('input',()=>{const v=Number($(id).value);if(!Number.isFinite(v))return;fn(v);applyModelTransform();});}
bindTransformField('modelScale',v=>{if(v>0)state.modelTransform.scale=v;});
['X','Y','Z'].forEach((a,i)=>{bindTransformField('modelOff'+a,v=>state.modelTransform.offset[i]=v);bindTransformField('modelRot'+a,v=>state.modelTransform.rot[i]=v);});
$('resetModelTransform').addEventListener('click',()=>{state.modelTransform={scale:1,rot:[0,0,0],offset:[0,0,0]};loadTransformFields();applyModelTransform();if(state.modelRoot)fitView();});
function onGltf(gltf,label){if(state.modelRoot)scene.remove(state.modelRoot);state.modelRoot=gltf.scene||gltf.scenes[0];state.modelRoot.traverse(o=>{if(o.isMesh)o.frustumCulled=false;});scene.add(state.modelRoot);if(!state.restoredTransformPending)state.modelTransform={scale:1,rot:[0,0,0],offset:[0,0,0]};state.restoredTransformPending=false;state.modelFileName=label;loadTransformFields();applyModelTransform();fitView();$('modelInfo').textContent=`已载入：${label}`;setStatus(`模型已就绪 · ${label}`,'');setLoading(false);}
function parseGLB(buf,label){setLoading(true,'正在解析 '+label+'…');setStatus('载入模型…','busy');try{new GLTFLoader().parse(buf,'',g=>onGltf(g,label),e=>{console.error(e);setStatus('模型载入失败：'+(e.message||e),'err');setLoading(false);$('modelInfo').textContent='载入失败：'+label;});}catch(e){console.error(e);setStatus('模型载入失败','err');setLoading(false);}}
$('modelFile').addEventListener('change',e=>{const f=e.target.files[0];if(!f)return;if(!f.name.toLowerCase().endsWith('.glb')){alert('请选择自包含 .glb 文件');return;}state.loadedFile=f;const fr=new FileReader();fr.onload=()=>{state.modelBytes=fr.result;parseGLB(fr.result,f.name);};fr.readAsArrayBuffer(f);});
$('clearModel').addEventListener('click',()=>{if(state.modelRoot){scene.remove(state.modelRoot);state.modelRoot=null;}state.loadedFile=null;state.modelTransform={scale:1,rot:[0,0,0],offset:[0,0,0]};loadTransformFields();$('modelInfo').textContent='未载入预览模型（仍可编辑节点）';setStatus('空白编辑器已就绪');fitView();});

// ───────────── Faded real game-aircraft reference ─────────────
function applyReferenceOpacity(){if(!state.referenceRoot)return;if(state.referenceMaterial){state.referenceMaterial.opacity=state.referenceOpacity;state.referenceMaterial.transparent=true;state.referenceMaterial.depthWrite=false;state.referenceMaterial.needsUpdate=true;}$('referenceOpacityText').textContent=Math.round(state.referenceOpacity*100)+'%';}
function onReferenceGltf(gltf,label){
  if(state.referenceRoot)scene.remove(state.referenceRoot);
  if(state.referenceMaterial)state.referenceMaterial.dispose();
  // Replace imported materials with one uniform unlit, x-ray ghost material.
  // This avoids opaque DDS/glTF materials or overlapping hull layers hiding the fade.
  state.referenceMaterial=new THREE.MeshBasicMaterial({color:0x63c8ff,transparent:true,opacity:state.referenceOpacity,depthWrite:false,depthTest:false,side:THREE.DoubleSide,toneMapped:false});
  state.referenceRoot=gltf.scene||gltf.scenes[0];state.referenceRoot.visible=true;state.referenceVisible=true;
  state.referenceRoot.traverse(o=>{if(!o.isMesh)return;o.frustumCulled=false;o.material=state.referenceMaterial;o.renderOrder=50;});
  scene.add(state.referenceRoot);state.modelRoot&&(state.modelRoot.visible=true);applyReferenceOpacity();fitView();
  $('referenceInfo').textContent=`参照：${label} · 统一半透明蓝色 x-ray 虚影 · 与本地模型同时显示`;$('toggleReference').disabled=false;$('clearReference').disabled=false;$('toggleReference').textContent='隐藏参照';setStatus(`已载入虚影参照 · ${label} · 本地模型保留`,'');
}
function parseReference(buf,label){setLoading(true,'正在解析参照模型 '+label+'…');try{new GLTFLoader().parse(buf,'',g=>{setLoading(false);onReferenceGltf(g,label);},e=>{setLoading(false);$('referenceInfo').textContent='参照解析失败：'+(e.message||e);});}catch(e){setLoading(false);$('referenceInfo').textContent='参照解析失败：'+e.message;}}
$('referenceFile').addEventListener('change',e=>{const f=e.target.files[0];if(!f)return;const fr=new FileReader();fr.onload=()=>parseReference(fr.result,f.name);fr.readAsArrayBuffer(f);});
$('referenceOpacity').addEventListener('input',e=>{state.referenceOpacity=Number(e.target.value);applyReferenceOpacity();});
$('toggleReference').addEventListener('click',()=>{if(!state.referenceRoot)return;state.referenceVisible=!state.referenceVisible;state.referenceRoot.visible=state.referenceVisible;$('toggleReference').textContent=state.referenceVisible?'显示参照':'隐藏参照';});
$('clearReference').addEventListener('click',()=>{if(state.referenceRoot)scene.remove(state.referenceRoot);if(state.referenceMaterial)state.referenceMaterial.dispose();state.referenceRoot=null;state.referenceMaterial=null;state.referenceVisible=true;$('referenceInfo').textContent='未载入参照模型';$('toggleReference').disabled=true;$('clearReference').disabled=true;});
$('findReferences').addEventListener('click',async()=>{if(!state.aircraftId){alert('请先连接游戏并读取一架飞机。');return;}try{const d=await(await fetch('/api/references?aircraft='+encodeURIComponent(state.aircraftId))).json();if(!d.ok)throw new Error(d.error);state.referenceCandidates=d.candidates;const s=$('referenceCandidates');s.innerHTML='';if(!d.candidates.length){s.innerHTML='<option value="">未找到已导出的同机 GLB</option>';s.disabled=true;$('referenceInfo').textContent='未找到。请先在 WT Asset Explorer 导出该机 GLB 到 Documents\\WT Exports，或直接选择本地参照 GLB。';return;}for(const c of d.candidates)s.add(new Option(c.name+' · '+Math.round(c.size/1048576)+' MB',c.token));s.disabled=false;$('referenceInfo').textContent=`找到 ${d.candidates.length} 个候选；选择后重新点「查找」旁的候选下拉并载入。`;s.onchange=()=>loadReferenceCandidate(Number(s.value));}catch(e){$('referenceInfo').textContent='查找失败：'+e.message;}});
async function loadReferenceCandidate(token){if(!Number.isFinite(token))return;setLoading(true,'正在载入本地游戏参照…');try{const r=await fetch('/api/reference?token='+token);if(!r.ok)throw new Error('读取失败');parseReference(await r.arrayBuffer(),state.referenceCandidates.find(c=>c.token===token)?.name||'game reference');}catch(e){setLoading(false);$('referenceInfo').textContent='参照读取失败：'+e.message;}}

// ───────────── v1.23 editable collision proxy ranges (fields + 3D gizmo drag) ─────────────
const dmGizmoGroup=new THREE.Group();dmGizmoGroup.name='dm-edit-gizmo';scene.add(dmGizmoGroup);
const DM_SIZE_NAMES=['fuse_dm','engine1_dm','engine2_dm','tank1_dm','pilot_dm','wing_l_dm','wing_r_dm','gear_l_dm','gear_r_dm','gear_c_dm'];
const DM_SIZE_LABELS={fuse_dm:'机身 fuse',engine1_dm:'引擎1',engine2_dm:'引擎2',tank1_dm:'油箱',pilot_dm:'驾驶员',wing_l_dm:'左翼',wing_r_dm:'右翼',gear_l_dm:'左起落架',gear_r_dm:'右起落架',gear_c_dm:'前/中心起落架'};
const DM_AXIS_VECS=[new THREE.Vector3(1,0,0),new THREE.Vector3(0,0,-1),new THREE.Vector3(0,1,0)];
const DM_AXIS_COLORS=[0xff6172,0x62e591,0x65b8ff];
let dmDragging=null;
function clearDmPreview(){
  while(dmPreviewGroup.children.length){const o=dmPreviewGroup.children.pop();if(o.geometry)o.geometry.dispose();if(o.material)o.material.dispose();}
}
function clearDmGizmo(){
  while(dmGizmoGroup.children.length){const o=dmGizmoGroup.children.pop();o.traverse(c=>{if(c.geometry)c.geometry.dispose();if(c.material){if(Array.isArray(c.material))c.material.forEach(m=>m.dispose());else c.material.dispose();}});}
}
function dmFullSize(v){if(!v)return null;if(v.kind==='box'&&Array.isArray(v.half))return v.half.map(x=>x*2);if(Array.isArray(v.radii))return v.radii.map(x=>x*2);return null;}
function dmSnapshotSizes(vols){const o={};for(const v of vols||[]){const z=dmFullSize(v);if(z)o[v.name]=z.slice();}return o;}
function dmSnapshotCenters(vols){const o={};for(const v of vols||[]){if(Array.isArray(v.center))o[v.name]=v.center.slice();}return o;}
function adoptDmGeometry(vols,shape,margin,fromSnapshot=false){
  state.dmFromSnapshot=!!fromSnapshot;
  state.dmVolumes=JSON.parse(JSON.stringify(vols||[]));state.dmGeneratedVolumes=JSON.parse(JSON.stringify(vols||[]));
  state.dmGeneratedSizes=dmSnapshotSizes(state.dmGeneratedVolumes);state.dmSizeDrafts=dmSnapshotSizes(state.dmGeneratedVolumes);
  state.dmGeneratedCenters=dmSnapshotCenters(state.dmGeneratedVolumes);state.dmCenterDrafts=dmSnapshotCenters(state.dmGeneratedVolumes);
  state.dmSizesDirty=false;state.dmSelected=null;state.dmPreviewShape=shape||state.dmPreviewShape;state.dmPreviewMargin=margin??state.dmPreviewMargin;
  renderDmPreview(true);
}
function applyDmSizeDrafts(){
  for(const v of state.dmVolumes){
    const s=state.dmSizeDrafts[v.name],c=state.dmCenterDrafts[v.name];
    if(Array.isArray(c))v.center=c.slice();
    if(!Array.isArray(s)||!s.length)continue;
    if(v.kind==='box')v.half=s.map(x=>x/2);else{v.radii=s.map(x=>x/2);}
    applyDmManualFlags(v);
  }
}
function applyDmManualFlags(v){
  const gs=state.dmGeneratedSizes[v.name]||[],gc=state.dmGeneratedCenters[v.name]||[];
  const ds=state.dmSizeDrafts[v.name]||[],dc=state.dmCenterDrafts[v.name]||[];
  const changedSize=ds.some((x,i)=>Math.abs(x-(gs[i]??x))>1e-6),changedCenter=dc.some((x,i)=>Math.abs(x-(gc[i]??x))>1e-6);
  if(changedSize&&v.kind!=='box'&&v.radii)v.kind='ellipsoid';
  v.manual=changedSize||changedCenter;
  v.manual_size=changedSize;v.manual_center=changedCenter;
}
function renderDmSizeControls(){
  const host=$('dmSizeControls');if(!host)return;const names=DM_SIZE_NAMES.filter(n=>Array.isArray(state.dmSizeDrafts[n]));
  if(!names.length){host.innerHTML='';$('dmSizeStatus').className='hint';$('dmSizeStatus').textContent='尚无几何草稿。生成或读取基础 DM 后，可逐盒修改尺寸与中心位置，或在右侧视口直接拖动。';return;}
  let html='<div class="dmsizehead"><span>碰撞体</span><span>X长</span><span>Y宽</span><span>Z高</span><span>X心</span><span>Y心</span><span>Z心</span></div>';
  for(const n of names){
    const s=state.dmSizeDrafts[n],c=state.dmCenterDrafts[n],gs=state.dmGeneratedSizes[n]||s,gc=state.dmGeneratedCenters[n]||c;
    html+=`<div class="dmsizerow${state.dmSelected===n?' selected':''}" data-dm-row="${esc(n)}"><span title="${esc(n)}">${esc(DM_SIZE_LABELS[n]||n)}</span>`;
    for(let i=0;i<3;i++)html+=`<input type="number" min="0.02" max="1000" step="0.05" value="${Number(s[i].toFixed(4))}" data-dm-prop="size" data-dm-size="${esc(n)}" data-dm-axis="${i}" class="${Math.abs(s[i]-gs[i])>1e-6?'changed':''}" aria-label="${esc(n)} ${['X','Y','Z'][i]} 尺寸">`;
    for(let i=0;i<3;i++)html+=`<input type="number" min="-1000" max="1000" step="0.05" value="${Number(c[i].toFixed(4))}" data-dm-prop="center" data-dm-size="${esc(n)}" data-dm-axis="${i}" class="${Math.abs(c[i]-gc[i])>1e-6?'changed':''}" aria-label="${esc(n)} ${['X','Y','Z'][i]} 中心">`;
    html+='</div>';
  }
  host.innerHTML=html;
  for(const inp of host.querySelectorAll('input'))inp.addEventListener('input',()=>{
    const n=inp.dataset.dmSize,axis=Number(inp.dataset.dmAxis),val=Number(inp.value),prop=inp.dataset.dmProp;
    if(!Number.isFinite(val)||(prop==='size'&&(val<0.02||val>1000))||(prop==='center'&&(val<-1000||val>1000)))return;
    (prop==='center'?state.dmCenterDrafts:state.dmSizeDrafts)[n][axis]=val;state.dmSizesDirty=true;applyDmSizeDrafts();
    const gen=prop==='center'?state.dmGeneratedCenters[n]:state.dmGeneratedSizes[n];inp.classList.toggle('changed',Math.abs(val-gen[axis])>1e-6);
    $('dmSizeStatus').className='hint status-err';$('dmSizeStatus').textContent='几何草稿已修改：线框与下方生成结果会在重新生成 DM 后更新。请确认已有不同 DM 的备份覆盖选项，再点生成按钮写入 CDK。';
    renderDmPreview(false);
  });
  $('dmSizeStatus').className='hint '+(state.dmSizesDirty?'status-err':'status-ok');
  $('dmSizeStatus').textContent=state.dmSizesDirty?'有手动尺寸／位置草稿尚未写入 DM。线框正在显示草稿；重新生成并写入后才会生效。':`已显示 ${names.length} 个碰撞体的生成尺寸与中心；可直接改数字，或在右侧点选框体后拖动。`;
}
function renderDmGizmo(){
  clearDmGizmo();if(!state.dmSelected||!dmPreviewGroup.visible)return;
  const v=(state.dmVolumes||[]).find(x=>x.name===state.dmSelected);if(!v)return;
  const center=toT(state.dmCenterDrafts[v.name]||v.center),box=v.kind==='box';
  const ext=box?v.half:v.radii;if(!Array.isArray(ext))return;
  const maxExt=Math.max(...ext),axisLen=maxExt+Math.min(2.5,Math.max(.35,maxExt*.45));
  for(let i=0;i<3;i++){
    const vec=DM_AXIS_VECS[i],color=DM_AXIS_COLORS[i];
    const arrow=new THREE.ArrowHelper(vec,center,axisLen,color,Math.min(.22,axisLen*.24),Math.min(.11,axisLen*.12));
    arrow.line.material.depthTest=false;arrow.line.material.transparent=true;arrow.line.renderOrder=2000;arrow.cone.material.depthTest=false;arrow.cone.material.transparent=true;arrow.cone.renderOrder=2000;dmGizmoGroup.add(arrow);
    const tip=new THREE.Mesh(new THREE.SphereGeometry(Math.min(.13,Math.max(.06,axisLen*.07)),12,8),new THREE.MeshBasicMaterial({color,depthTest:false,transparent:true,opacity:.95}));
    tip.position.copy(center).addScaledVector(vec,axisLen+.05);tip.userData={dmTool:'move',axis:i};tip.renderOrder=2004;dmGizmoGroup.add(tip);
    for(const sign of [-1,1]){
      const face=new THREE.Mesh(new THREE.BoxGeometry(.13,.13,.13),new THREE.MeshBasicMaterial({color:0xffe082,depthTest:false,transparent:true,opacity:.96}));
      face.position.copy(center).addScaledVector(vec,sign*(ext[i]+.06));face.userData={dmTool:'resize',axis:i,sign};face.renderOrder=2003;dmGizmoGroup.add(face);
    }
  }
}
function renderDmPreview(rebuildControls=true){
  clearDmPreview();const vols=Array.isArray(state.dmVolumes)?state.dmVolumes:[];
  if(!vols.some(v=>v.name===state.dmSelected))state.dmSelected=null;
  for(const v of vols){
    if(!v||!Array.isArray(v.center))continue;
    const selected=state.dmSelected===v.name,isFuse=v.name==='fuse_dm',isGear=String(v.name).includes('gear'),baseColor=isFuse?'#4de6e0':isGear?'#ffc857':'#6fa8ff',color=selected?'#ffffff':baseColor;
    if(v.kind==='box'&&Array.isArray(v.half)){
      const geo=new THREE.BoxGeometry(v.half[0]*2,v.half[2]*2,v.half[1]*2);
      const mesh=new THREE.Mesh(geo,new THREE.MeshBasicMaterial({color,transparent:true,opacity:selected?.15:(isFuse?.075:isGear?.06:.035),depthWrite:false,side:THREE.DoubleSide}));
      mesh.position.copy(toT(v.center));mesh.userData.dmName=v.name;mesh.renderOrder=selected?1500:0;dmPreviewGroup.add(mesh);
      const edge=new THREE.LineSegments(new THREE.EdgesGeometry(geo),new THREE.LineBasicMaterial({color,transparent:true,opacity:selected?1:(isFuse?.95:isGear?.92:.68),depthTest:!selected}));edge.position.copy(mesh.position);edge.renderOrder=1001;dmPreviewGroup.add(edge);
    }else if((v.kind==='sphere'||v.kind==='ellipsoid')&&Array.isArray(v.radii)){
      const wire=new THREE.Mesh(new THREE.SphereGeometry(1,24,12),new THREE.MeshBasicMaterial({color,wireframe:true,transparent:true,opacity:selected?1:.58,depthTest:!selected}));
      wire.position.copy(toT(v.center));wire.scale.set(v.radii[0],v.radii[2],v.radii[1]);wire.userData.dmName=v.name;wire.renderOrder=selected?1500:1001;dmPreviewGroup.add(wire);
    }
  }
  dmPreviewGroup.visible=!!(state.dmPreviewVisible&&state.touchdownVisible&&vols.length);
  const status=$('dmPreviewStatus');if(status){if(vols.length){status.textContent=`已加载 ${vols.length} 个碰撞代理范围（${state.dmPreviewShape||'box'}，外扩 ${state.dmPreviewMargin??'?'}×）：亮青=机身 fuse_dm，金黄=gear_l/r/c_dm，蓝=engine/tank/pilot/wing。${state.dmSizesDirty?'当前线框包含尚未写入的手动尺寸／位置草稿。':(vols.some(v=>v.manual)?'包含已写入的手动尺寸／位置。':'线框是近似碰撞范围，不是精确伤害模型。')}${state.dmSelected?' 已选中 '+state.dmSelected+'：白色高亮；拖盒体在屏幕平面移动，拖三色箭头沿单轴移动，拖面上的小黄块调该轴尺寸。':(!vols.some(v=>v.manual)?' 在视口点击任一碰撞盒即可选中并拖动。':'')}`;}else if($('dmPreviewStatus').dataset.error){status.textContent=$('dmPreviewStatus').dataset.error;}else{status.textContent='尚无自动生成 DM 的几何预览。请在本页生成基础 DM，或点「读取本次构建的碰撞范围」；复用已有 DM 没有几何数据。';}}
  const b=$('toggleDmPreviewBtn');if(b)b.textContent=state.dmPreviewVisible?'隐藏碰撞范围预览':'显示碰撞范围预览';
  renderDmGizmo();if(rebuildControls)renderDmSizeControls();
}
async function loadDmPreview(showMessage=true){
  if(!state.buildId){if(showMessage){$('dmPreviewStatus').dataset.error='尚无当前会话的构建 ID，请先生成视觉 DAG 并完成一次基础 DM。';renderDmPreview();}return;}
  try{const r=await fetch('/api/dm/preview?build_id='+encodeURIComponent(state.buildId)),d=await r.json();if(!r.ok||!d.ok)throw new Error(d.error||'读取失败');
    if(!d.available){if(state.dmFromSnapshot&&state.dmVolumes.length){renderDmPreview();return;}state.dmVolumes=[];state.dmGeneratedVolumes=[];state.dmSizeDrafts={};state.dmGeneratedSizes={};state.dmCenterDrafts={};state.dmGeneratedCenters={};state.dmSizesDirty=false;state.dmSelected=null;state.dmFromSnapshot=false;$('dmPreviewStatus').dataset.error=d.error||'该构建没有可预览的自动生成 DM 范围（可能是复用 DM 或尚未生成）。';renderDmPreview();return;}
    $('dmPreviewStatus').dataset.error='';if(state.dmPreviewVisible!==false)state.dmPreviewVisible=true;adoptDmGeometry(d.volumes,d.shape,d.margin);
  }catch(e){$('dmPreviewStatus').dataset.error='碰撞范围预览读取失败：'+e.message;renderDmPreview();}
}
$('toggleDmPreviewBtn').addEventListener('click',()=>{if(!state.dmVolumes.length&&state.buildId){loadDmPreview().then(()=>{if(state.dmVolumes.length){state.dmPreviewVisible=true;renderDmPreview();}});return;}state.dmPreviewVisible=!state.dmPreviewVisible;renderDmPreview();});
$('loadDmPreviewBtn').addEventListener('click',()=>loadDmPreview(true));
$('resetDmSizesBtn').addEventListener('click',()=>{
  if(!state.dmGeneratedVolumes.length){$('dmSizeStatus').className='hint status-err';$('dmSizeStatus').textContent='尚未生成过可重置尺寸的 DM。';return;}
  adoptDmGeometry(state.dmGeneratedVolumes,state.dmPreviewShape,state.dmPreviewMargin);
});
function dmProjectWorld(v){const p=v.clone().project(camera),r=canvas.getBoundingClientRect();return{x:r.left+(p.x+1)*r.width/2,y:r.top+(1-p.y)*r.height/2};}
canvas.addEventListener('pointerdown',e=>{
  if(e.button!==0||dragging||draggingTouchdown||!dmPreviewGroup.visible)return;updatePointer(e);
  const toolHits=raycaster.intersectObjects(dmGizmoGroup.children.filter(o=>o.userData&&o.userData.dmTool),false);
  if(toolHits.length&&state.dmSelected){
    const h=toolHits[0].object,nm=state.dmSelected,axis=h.userData.axis,center=toT(state.dmCenterDrafts[nm]);const p0=dmProjectWorld(center),p1=dmProjectWorld(center.clone().add(DM_AXIS_VECS[axis]));
    dmDragging={mode:h.userData.dmTool,axis,sign:h.userData.sign||0,name:nm,startX:e.clientX,startY:e.clientY,startCenter:state.dmCenterDrafts[nm].slice(),startSize:state.dmSizeDrafts[nm].slice(),vecPx:{x:p1.x-p0.x,y:p1.y-p0.y}};
    controls.enabled=false;try{canvas.setPointerCapture(e.pointerId);}catch(_){}canvas.style.cursor='grabbing';e.stopPropagation();e.preventDefault();return;
  }
  const bodyHits=raycaster.intersectObjects(dmPreviewGroup.children.filter(o=>o.isMesh&&o.userData&&o.userData.dmName),false);if(!bodyHits.length)return;
  const nm=bodyHits[0].object.userData.dmName;state.dmSelected=nm;renderDmPreview(true);updatePointer(e);
  const center=toT(state.dmCenterDrafts[nm]);dragPlane.setFromNormalAndCoplanarPoint(camera.getWorldDirection(new THREE.Vector3()).negate(),center);
  const hit=raycaster.ray.intersectPlane(dragPlane,new THREE.Vector3());if(!hit)return;
  dmDragging={mode:'body',name:nm,startX:e.clientX,startY:e.clientY,startCenter:state.dmCenterDrafts[nm].slice(),startHit:hit};
  controls.enabled=false;try{canvas.setPointerCapture(e.pointerId);}catch(_){}canvas.style.cursor='grabbing';e.stopPropagation();e.preventDefault();
},true);
canvas.addEventListener('pointermove',e=>{
  if(!dmDragging)return;const d=dmDragging,dx=e.clientX-d.startX,dy=e.clientY-d.startY;
  if(d.mode==='body'){
    updatePointer(e);const hit=raycaster.ray.intersectPlane(dragPlane,new THREE.Vector3());if(!hit)return;const wd=hit.clone().sub(d.startHit);
    state.dmCenterDrafts[d.name]=d.startCenter.map((x,i)=>Math.round((x+[wd.x,-wd.z,wd.y][i])*10000)/10000);
  }else{
    const denom=d.vecPx.x*d.vecPx.x+d.vecPx.y*d.vecPx.y;if(denom<1e-9)return;const meters=(dx*d.vecPx.x+dy*d.vecPx.y)/denom;
    if(d.mode==='move')state.dmCenterDrafts[d.name][d.axis]=Math.round((d.startCenter[d.axis]+meters)*10000)/10000;
    else state.dmSizeDrafts[d.name][d.axis]=Math.max(.02,Math.round((d.startSize[d.axis]+d.sign*2*meters)*10000)/10000);
  }
  state.dmSizesDirty=true;applyDmSizeDrafts();renderDmPreview(true);e.stopPropagation();e.preventDefault();
},true);
function endDmDrag(e){if(!dmDragging)return;dmDragging=null;controls.enabled=true;canvas.style.cursor='';try{canvas.releasePointerCapture(e.pointerId);}catch(_){}}
canvas.addEventListener('pointerup',endDmDrag,true);canvas.addEventListener('pointercancel',endDmDrag,true);

// ───────────── Marker creation, selection, dragging ─────────────
function createMarker(name,p){const cat=category(name),g=new THREE.Group();g.position.copy(toT(p));const mat=new THREE.MeshBasicMaterial({color:cat.color,depthTest:false,transparent:true,opacity:.94});const sp=new THREE.Mesh(sphereGeo,mat);sp.userData.emitterName=name;sp.renderOrder=999;g.add(sp);if(cat.key==='flame'||cat.key==='exhaust'){const a=new THREE.ArrowHelper(new THREE.Vector3(-1,0,0),new THREE.Vector3(),.62,cat.color,.21,.13);a.line.material.depthTest=false;a.cone.material.depthTest=false;a.line.renderOrder=998;a.cone.renderOrder=998;g.add(a);}markerGroup.add(g);state.markers.set(name,{group:g,sphere:sp,row:null});}
function refreshMarker(n){const m=state.markers.get(n);if(m)m.group.position.copy(toT(state.layout.emitters[n]));}
function selectMarker(n){if(state.selected&&state.markers.get(state.selected)){const o=state.markers.get(state.selected);o.sphere.scale.setScalar(1);o.sphere.material.color.set(category(state.selected).color);o.row?.classList.remove('selected');}state.selected=n||null;if(!n||!state.markers.get(n)){$('selectedInfo').textContent='未选中节点';return;}const m=state.markers.get(n);m.sphere.scale.setScalar(1.65);m.sphere.material.color.setHex(0xffffff);m.row?.classList.add('selected');m.row?.scrollIntoView({block:'nearest'});$('selectedInfo').textContent=`${n}  [ ${state.layout.emitters[n].map(v=>v.toFixed(3)).join(' , ')} ]`;}
function updatePointer(e){const r=canvas.getBoundingClientRect();pointer.x=(e.clientX-r.left)/r.width*2-1;pointer.y=-(e.clientY-r.top)/r.height*2+1;raycaster.setFromCamera(pointer,camera);}
canvas.addEventListener('pointerdown',e=>{if(e.button!==0)return;updatePointer(e);const hits=raycaster.intersectObjects([...state.markers.values()].map(m=>m.sphere),false);const tdHits=raycaster.intersectObjects([...state.touchdownHandles.values()].filter(h=>h.group.visible).map(h=>h.sphere),false);if(tdHits.length&&(!hits.length||tdHits[0].distance<hits[0].distance))return;if(!hits.length)return;const n=hits[0].object.userData.emitterName;selectMarker(n);dragging=n;controls.enabled=false;const m=state.markers.get(n);dragPlane.setFromNormalAndCoplanarPoint(camera.getWorldDirection(new THREE.Vector3()).negate(),m.group.position);canvas.setPointerCapture(e.pointerId);canvas.style.cursor='grabbing';e.stopPropagation();e.preventDefault();},true);
canvas.addEventListener('pointermove',e=>{if(!dragging)return;updatePointer(e);const hit=raycaster.ray.intersectPlane(dragPlane,new THREE.Vector3());if(!hit)return;const m=state.markers.get(dragging);m.group.position.copy(hit);const p=toWT(hit);state.layout.emitters[dragging]=p;m.row?.querySelectorAll('input').forEach((inp,i)=>{inp.value=p[i];});$('selectedInfo').textContent=`${dragging}  [ ${p.map(v=>v.toFixed(3)).join(' , ')} ]`;e.stopPropagation();e.preventDefault();},true);
function endDrag(e){if(!dragging)return;dragging=null;controls.enabled=true;canvas.style.cursor='';try{canvas.releasePointerCapture(e.pointerId);}catch(_){}}
canvas.addEventListener('pointerup',endDrag,true);canvas.addEventListener('pointercancel',endDrag,true);

// ───────────── Draggable touchdown clip handles (same raycast/plane pattern as markers) ─────────────
const TD={L:{label:'左轮',clip:'_ClipLGear',color:'#7dff9a'},R:{label:'右轮',clip:'_ClipRGear',color:'#ff7897'},C:{label:'中心轮',clip:'_ClipCGear',color:'#ffd166'}};
let draggingTouchdown=null;
function tdLabelSprite(key){
  const c=document.createElement('canvas');c.width=96;c.height=64;const g=c.getContext('2d');g.font='bold 48px Arial';g.textAlign='center';g.textBaseline='middle';g.fillStyle=TD[key].color;g.fillText(key,48,33);
  const tex=new THREE.CanvasTexture(c);tex.colorSpace=THREE.SRGBColorSpace;const sp=new THREE.Sprite(new THREE.SpriteMaterial({map:tex,depthTest:false,transparent:true}));sp.scale.set(.52,.35,1);sp.position.set(0,.34,0);sp.renderOrder=1003;return sp;
}
function selectTouchdown(key){
  if(!state.touchdownHandles.has(key))return;
  selectMarker(null);state.selectedTouchdown=key;
  for(const [k,h] of state.touchdownHandles){const on=k===key;h.sphere.scale.setScalar(on?1.65:1);h.sphere.material.color.set(on?'#ffffff':TD[k].color);}
  const p=state.touchdownPositions[key];$('selectedInfo').textContent=`着地点 ${TD[key].label} ${TD[key].clip} [ ${p.map(v=>v.toFixed(3)).join(' , ')} ]`;
}
function setTouchdownHandle(key,p){
  let h=state.touchdownHandles.get(key);
  if(!h){
    const g=new THREE.Group(),mat=new THREE.MeshBasicMaterial({color:TD[key].color,depthTest:false,transparent:true,opacity:.96});
    const sp=new THREE.Mesh(new THREE.SphereGeometry(.23,24,16),mat);sp.userData.touchdownKey=key;sp.renderOrder=1002;g.add(sp);g.add(tdLabelSprite(key));touchdownGroup.add(g);h={group:g,sphere:sp};state.touchdownHandles.set(key,h);
  }
  state.touchdownPositions[key]=p.map(r3);h.group.position.copy(toT(p));h.group.visible=true;
  if(state.selectedTouchdown===key)$('selectedInfo').textContent=`着地点 ${TD[key].label} ${TD[key].clip} [ ${p.map(v=>v.toFixed(3)).join(' , ')} ]`;
}
function syncTouchdownFromFields(fit=false){
  for(const k of clipKeys){
    const vals=clipAxes.map(a=>$('clip'+k+a).value.trim());
    const h=state.touchdownHandles.get(k);
    if(vals.every(v=>v!==''&&Number.isFinite(Number(v))))setTouchdownHandle(k,vals.map(Number));
    else {state.touchdownPositions[k]=null;if(h)h.group.visible=false;}
  }
  touchdownGroup.visible=state.touchdownVisible&&state.touchdownHandles.size>0;
  if(fit&&state.touchdownVisible&&state.touchdownHandles.size&&!state.touchdownFitOnce){state.touchdownFitOnce=true;fitView();}
}
function updateTouchdownVisibility(show){
  state.touchdownVisible=show;syncTouchdownFromFields(false);renderDmPreview();
  if(show&&state.touchdownHandles.size&&!state.touchdownFitOnce){state.touchdownFitOnce=true;fitView();}
}
canvas.addEventListener('pointerdown',e=>{
  if(e.button!==0)return;updatePointer(e);const hits=raycaster.intersectObjects([...state.touchdownHandles.values()].filter(h=>h.group.visible).map(h=>h.sphere),false);if(!hits.length)return;
  const markerHits=raycaster.intersectObjects([...state.markers.values()].map(h=>h.sphere),false);if(markerHits.length&&markerHits[0].distance<hits[0].distance)return;const k=hits[0].object.userData.touchdownKey;if(!k||!state.touchdownPositions[k])return;selectTouchdown(k);draggingTouchdown=k;controls.enabled=false;
  dragPlane.setFromNormalAndCoplanarPoint(camera.getWorldDirection(new THREE.Vector3()).negate(),state.touchdownHandles.get(k).group.position);
  canvas.setPointerCapture(e.pointerId);canvas.style.cursor='grabbing';e.stopPropagation();e.preventDefault();
},true);
canvas.addEventListener('pointermove',e=>{
  if(!draggingTouchdown)return;const k=draggingTouchdown;updatePointer(e);const hit=raycaster.ray.intersectPlane(dragPlane,new THREE.Vector3());if(!hit)return;
  const p=toWT(hit);setTouchdownHandle(k,p);for(let i=0;i<3;i++)$('clip'+k+clipAxes[i]).value=p[i];$('clipStatus').textContent=`正在拖动 ${TD[k].clip}：X=${p[0].toFixed(3)}，Y=${p[1].toFixed(3)}，Z=${p[2].toFixed(3)} 米。松开后需重新生成并写入 DM，再在 AssetViewer 导出才生效。`;
  e.stopPropagation();e.preventDefault();
},true);
function endTouchdownDrag(e){if(!draggingTouchdown)return;draggingTouchdown=null;controls.enabled=true;canvas.style.cursor='';try{canvas.releasePointerCapture(e.pointerId);}catch(_){}}
canvas.addEventListener('pointerup',endTouchdownDrag,true);canvas.addEventListener('pointercancel',endTouchdownDrag,true);
for(const k of ['L','R','C'])for(const a of ['X','Y','Z'])$('clip'+k+a).addEventListener('input',()=>syncTouchdownFromFields(false));
function renderLegend(){const counts=new Map();for(const n of Object.keys(state.layout.emitters)){const c=category(n);if(!counts.has(c.key))counts.set(c.key,{c,n:0});counts.get(c.key).n++;}const el=$('markerLegend');if(!counts.size){el.innerHTML='<span class="hint">暂无节点 · 加入挂载或特效节点后自动生成图例</span>';return;}el.innerHTML=[...counts.values()].map(({c,n})=>`<span title="${esc(c.label)}"><i class="dot" style="background:${c.color}"></i>${esc(c.label)} ×${n}</span>`).join('');}
function refreshCandidateSelect(){const s=$('candidateSelect');if(!state.aircraftId){s.innerHTML='<option value="">连接并读取飞机后选择可用节点…</option>';s.disabled=true;$('addCandidate').disabled=true;return;}const names=[...new Set([...(state.allEmitters||[]),...(state.effectCandidates||[])])].filter(n=>!state.layout.emitters[n]);s.innerHTML='';if(!names.length){s.innerHTML='<option value="">没有尚未加入的游戏节点（可自定义新增）</option>';s.disabled=true;$('addCandidate').disabled=true;return;}s.add(new Option('选择游戏发射器 / 尾焰节点…',''));for(const n of names)s.add(new Option(`${n} · ${category(n).label}`,n));s.disabled=false;$('addCandidate').disabled=false;}
function renderMarkers(){const q=($('markerSearch').value||'').trim().toLowerCase(),list=$('markerList');list.innerHTML='';const names=Object.keys(state.layout.emitters).filter(n=>!q||n.toLowerCase().includes(q));$('markerCount').textContent=Object.keys(state.layout.emitters).length;renderLegend();refreshCandidateSelect();if(!names.length){list.innerHTML=`<div class="empty">${Object.keys(state.layout.emitters).length?'没有匹配的节点':'空白布局 · 连接游戏后导入预设节点，或点「＋ 新增节点」'}</div>`;return;}for(const n of names){const p=state.layout.emitters[n],c=category(n),row=document.createElement('div');row.className='mrow'+(n===state.selected?' selected':'');row.dataset.name=n;row.innerHTML=`<i class="swatch" style="background:${c.color}"></i><span class="name" title="${esc(n)} · ${esc(c.label)}">${esc(n)}</span>`+['x','y','z'].map((a,i)=>`<input type="number" step="0.05" value="${p[i]}" data-axis="${i}" aria-label="${esc(n)} ${a}">`).join('')+`<button class="del" title="删除节点">×</button>`;const m=state.markers.get(n);if(m)m.row=row;row.addEventListener('click',e=>{if(!['INPUT','BUTTON'].includes(e.target.tagName))selectMarker(n);});row.querySelectorAll('input').forEach(inp=>{inp.addEventListener('change',()=>{const i=+inp.dataset.axis,v=+inp.value;if(!Number.isFinite(v)){inp.value=state.layout.emitters[n][i];return;}state.layout.emitters[n][i]=r3(v);refreshMarker(n);selectMarker(n);});inp.addEventListener('focus',()=>selectMarker(n));inp.addEventListener('keydown',e=>e.stopPropagation());});row.querySelector('.del').addEventListener('click',e=>{e.stopPropagation();removeMarker(n);});list.appendChild(row);}}
function rebuildMarkers(){for(const m of state.markers.values()){markerGroup.remove(m.group);m.sphere.material.dispose();}state.markers.clear();for(const [n,p] of Object.entries(state.layout.emitters))createMarker(n,p);state.selected=null;$('selectedInfo').textContent='未选中节点';renderMarkers();}
function removeMarker(n){if(!state.markers.has(n))return;markerGroup.remove(state.markers.get(n).group);state.markers.delete(n);delete state.layout.emitters[n];if(state.selected===n)state.selected=null;renderMarkers();}
function addNodes(names,label){const fresh=[];for(const n of names){if(state.layout.emitters[n])continue;const a=fresh.length*2.39996,r=1.8+Math.min(fresh.length*.11,2.0);state.layout.emitters[n]=[r3(Math.cos(a)*r),r3(Math.sin(a)*r),-.8];fresh.push(n);}if(!fresh.length){alert('所选节点都已在当前布局中。');return;}rebuildMarkers();selectMarker(fresh[0]);setStatus(`${label}：新增 ${fresh.length} 个节点，第一个已选中；请拖动到模型正确位置`,'');alert(`已加入 ${fresh.length} 个节点并自动选中第一个「${fresh[0]}」。圆环坐标只是占位值，请拖动或用坐标输入定位。`);}
$('markerSearch').addEventListener('input',renderMarkers);
$('addCandidate').addEventListener('click',()=>{const n=$('candidateSelect').value;if(!n){alert('请先从下拉列表选择一个可用节点。');return;}addNodes([n],'候选节点 '+n);});
$('addFlameNodes').addEventListener('click',()=>{const names=(state.effectCandidates&&state.effectCandidates.length)?state.effectCandidates:['jet_flame1','jet_flame2','emtr_exhaust1','emtr_exhaust2'];addNodes(names,'尾焰/排气节点');});
$('addMarker').addEventListener('click',()=>{const n=(prompt('新节点名（小写字母、数字、下划线，如 aim_9_009 或 jet_flame3）')||'').trim();if(!n)return;if(!/^[a-z][a-z0-9_]{0,79}$/.test(n)){alert('名称需小写字母开头，仅含 a-z、0-9、_');return;}if(state.layout.emitters[n]){alert('节点已存在，已选中。');selectMarker(n);return;}let base=[0.35,0,0];if(state.selected){const b=state.layout.emitters[state.selected];base=[r3(b[0]+.35),b[1],b[2]];}state.layout.emitters[n]=base;rebuildMarkers();selectMarker(n);});
$('syncTwins').addEventListener('click',()=>{if(!state.selected){alert('请先选中奇数结尾节点，如 aim_9_001');return;}const m=state.selected.match(/^(.*_)(\d+)$/);if(!m||+m[2]%2===0){alert('请选奇数结尾节点');return;}const twin=m[1]+String(+m[2]+1).padStart(m[2].length,'0');if(!state.layout.emitters[twin]){alert('找不到对应偶数节点：'+twin);return;}const a=state.layout.emitters[state.selected];state.layout.emitters[twin]=[a[0],-a[1],a[2]];refreshMarker(twin);renderMarkers();selectMarker(state.selected);});
$('clearLayout').addEventListener('click',()=>{if(!Object.keys(state.layout.emitters).length)return;if(!confirm('清空全部节点？'))return;state.layout={emitters:{}};rebuildMarkers();fitView();});

// ───────────── Game connection and dynamic resources ─────────────
async function post(url,body){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}),d=await r.json();if(!r.ok||d.ok===false)throw new Error(d.error||'请求失败');return d;}
async function loadRootSources(){
  try{const pre=await(await fetch('/api/root_config/presets')).json();const s=$('rootDonor');const prev=s.value;s.innerHTML='';const pg=document.createElement('optgroup');pg.label='预置根配置继承模板（F-15EX / J35 / Su-35S）';let firstOk='';for(const r of (pre.roots||[])){const o=document.createElement('option');o.value=r.id;o.textContent=`预置 · ${r.label}${r.available?'':'（本机尚未读取到库存根，暂不可用）'}`;o.disabled=!r.available;pg.appendChild(o);if(r.available&&!firstOk)firstOk=r.id;}s.appendChild(pg);const cg=document.createElement('optgroup');cg.label='本机全部库存载具（继承其完整根配置）';for(const id of (state.aircraftIds||[])){if((pre.roots||[]).some(r=>r.id===id))continue;const o=document.createElement('option');o.value=id;o.textContent=id;cg.appendChild(o);}s.appendChild(cg);s.disabled=!(state.aircraftIds||[]).length;if(prev&&[...s.options].some(o=>o.value===prev&&!o.disabled))s.value=prev;else if(firstOk)s.value=firstOk;else if(s.options.length)s.selectedIndex=0;}catch(e){}
}
async function refreshModelIdOptions(){try{const d=await(await fetch('/api/models/custom')).json();if(!d.ok)return;const dl=$('modelIdOptions');dl.innerHTML='';for(const id of d.ids){const o=document.createElement('option');o.value=id;dl.appendChild(o);}}catch(_){}}
function populateCatalog(ids){state.aircraftIds=ids;const dl=$('aircraftList');dl.innerHTML='';const s=$('aircraftId');const prev=s.value;s.innerHTML='';const ph=document.createElement('option');ph.value='';ph.textContent=`选择库存载具（${ids.length} 架可用）…`;s.appendChild(ph);for(const id of ids){const o1=document.createElement('option');o1.value=id;dl.appendChild(o1);const o=document.createElement('option');o.value=id;o.textContent=id;s.appendChild(o);}s.disabled=!ids.length;if(ids.includes(prev))s.value=prev;loadRootSources();refreshModelIdOptions();loadDmTemplates();}
function showVehicleProfile(d){
  const c=d.controllers||{},s=d.flight_model_summary||{},rs=d.root_summary||{};const allRows=(d.presets||[]).reduce((n,p)=>n+((p.rows||[]).length||0),0);
  $('vehicleProfile').innerHTML=`<div class="prow"><b>✓ 一次读取完成：</b>根配置 <code>${esc(d.id)}.blk</code>（${d.root_config_bytes||0} 字节 · ${rs.keys||'?'} 个顶层块） → 飞模 ${esc(d.fmFile||'无')}（${s.keys||'?'} 组数据 · ${d.engine_count||0} 台发动机） → 控制器／飞控 → ${d.presets.length} 个挂载预设、${allRows} 条挂点记录、${d.all_emitters.length} 个发射器名。</div><div class="prow"><b>控制器能力：</b>${((c.available||[]).map(x=>`<span class="pbadge">${esc(x)}</span>`).join(' '))||'—'}</div><div class="prow"><b>飞控辅助：</b>${c.fly_by_wire_modes?.length?'电传模式 '+c.fly_by_wire_modes.length+' 组':'无电传列表'} · ${c.autopilot_channels?.length?'自动驾驶通道 '+c.autopilot_channels.map(esc).join('/'):'无自动驾驶列表'} · ${c.instructor_configured?'有 Instructor 参数':'无 Instructor 参数'}</div>`;
}
$('loadAircraftBtn').addEventListener('click',async()=>{
  const id=$('aircraftId').value;if(!id)return;$('loadAircraftBtn').disabled=true;$('aircraftStatus').textContent='正在一次读取根配置、飞模、控制器能力和全部预设（不逐项再请求）…';
  try{const res=await fetch('/api/aircraft?id='+encodeURIComponent(id)),d=await res.json();if(!d.ok)throw new Error(d.error);
    state.aircraftId=id;state.schema=d.schema;state.flightOverrides={};state.flightAppliedSignature=null;state.flightAppliedTarget=null;state.effectCandidates=d.effect_candidates||[];state.allEmitters=d.all_emitters||[];state.presets=d.presets||[];
    const ps=$('presetSelect');ps.innerHTML='';for(const p of state.presets){const o=document.createElement('option');o.value=p.name;o.textContent=`${p.name} · ${(p.rows||[]).length} 个挂点`;ps.appendChild(o);}
    if(state.pendingRestore&&state.pendingRestore.aircraftId===id){const pending=state.pendingRestore;const valid=new Set(d.schema.groups.flatMap(g=>g.params.map(p=>p.id)));state.flightOverrides={};for(const [k,v] of Object.entries(pending.overrides||{}))if(valid.has(k)&&Number.isFinite(Number(v)))state.flightOverrides[k]=Number(v);if(pending.preset&&[...ps.options].some(o=>o.value===pending.preset))ps.value=pending.preset;state.pendingRestore=null;$('progressStatus').className='hint status-ok';$('progressStatus').textContent=`已从进度 TXT 恢复飞控改动 ${Object.keys(state.flightOverrides).length} 项，并恢复挂载预设 ${ps.value||'（无）'}。`;}
    ps.disabled=!state.presets.length;$('addPresetNodes').disabled=!state.presets.length;$('addAllNodes').disabled=!state.allEmitters.length;$('resetFlight').style.display='';
    const mw=$('missionWeapon');mw.innerHTML='';for(const p of state.presets){const o=document.createElement('option');o.value=p.name;o.textContent=p.name;mw.appendChild(o);}mw.disabled=!state.presets.length;delete mw.dataset.edited;
    if($('rootDonor').querySelector(`option[value="${CSS.escape(id)}"]`))$('rootDonor').value=id;
    $('aircraftStatus').textContent=`库存 ${id} · 外观模型 ${d.model||'?'} · 飞模 ${d.fmFile||'无'} · 全部数据保存在浏览器内存，尚未写入任何游戏文件。`;$('aircraftStatus').className='hint status-ok';$('presetStatus').textContent='';showVehicleProfile(d);renderFlight();refreshCandidateSelect();
    if(state.presets.length)loadPresetInfo();else {$('presetStatus').textContent='此机没有可选挂载预设';$('missionWeapon').disabled=true;}
  }catch(e){$('aircraftStatus').textContent='读取失败：'+e.message;$('aircraftStatus').className='hint status-err';}finally{$('loadAircraftBtn').disabled=false;}
});
$('presetSelect').addEventListener('change',loadPresetInfo);
function loadPresetInfo(){
  const id=state.aircraftId,p=$('presetSelect').value;if(!id||!p)return;const d=state.presets.find(x=>x.name===p);if(!d){$('presetStatus').textContent='该预设不在本次读取的配置档案中';$('presetStatus').className='hint status-err';return;}
  state.presetInfo={aircraft:id,preset:p,preset_blk:d.blk,rows:d.rows||[],emitters:d.emitters||[]};
  const mw=$('missionWeapon');if([...mw.options].some(o=>o.value===p)&&!mw.dataset.edited)mw.value=p;
  const warn=d.read_warning?'（部分定义未读到：'+d.read_warning+'）':'';$('presetStatus').textContent=`来自一次读取档案 · ${p} · ${state.presetInfo.rows.length} 个武器挂点 · 需要 ${state.presetInfo.emitters.length} 个发射器节点${warn}`;$('presetStatus').className='hint '+(!d.read_warning?'status-ok':'status-err');
}
$('addPresetNodes').addEventListener('click',()=>{if(!state.presetInfo)loadPresetInfo();if(state.presetInfo)addNodes(state.presetInfo.emitters,'挂载 '+state.presetInfo.preset);});
$('addAllNodes').addEventListener('click',()=>{if(!state.allEmitters.length){alert('当前读取的载具没有发射器或尚未读取。');return;}addNodes(state.allEmitters,'整机发射器');});
$('connectBtn').addEventListener('click',async()=>{const b=$('connectBtn');b.disabled=true;$('gameStatus').textContent='正在验证根目录并定位只读解包缓存…';$('cdkStatus').className='hint';$('cdkStatus').textContent='正在检查 WarThunderCDK 路径…';try{const d=await post('/api/connect',{game_dir:$('gameDir').value.trim(),cdk_dir:$('cdkDir').value.trim()});populateCatalog(d.aircraft);$('gameStatus').textContent=`已连接 · ${d.aircraft_count} 架飞机 · 数据只在内存中按需读取`;$('gameStatus').className='hint mono status-ok';$('cdkStatus').textContent=d.cdk_available?`CDK 可用：${d.cdk_dir}`:d.cdk_warning;$('cdkStatus').className='hint '+(d.cdk_available?'status-ok':'status-err');$('loadAircraftBtn').disabled=false;setStatus(`已连接游戏资源（${d.aircraft_count} 架飞机） · 尚未载入模型`,'');}catch(e){$('gameStatus').textContent='连接失败：'+e.message;$('gameStatus').className='hint mono status-err';$('loadAircraftBtn').disabled=true;}finally{b.disabled=false;}});

// ───────────── Dynamic flight parameter form ─────────────
function renderFlight(){const form=$('flightForm');form.innerHTML='';const empty=$('flightEmpty');if(!state.schema||!state.schema.groups.length){empty.style.display='';$('flightCount').textContent='0';return;}empty.style.display='none';let changed=0;for(const g of state.schema.groups){const w=document.createElement('div');w.className='flight-group';w.innerHTML=`<h3>${esc(g.label)}</h3>`;for(const p of g.params){const val=state.flightOverrides[p.id]??p.baseline;if(state.flightOverrides[p.id]!==undefined)changed++;const row=document.createElement('div');row.className='param'+(state.flightOverrides[p.id]!==undefined?' changed':'');row.dataset.pid=p.id;row.innerHTML=`<div class="plabel">${esc(p.label)}</div><div class="pinwrap"><input type="number" step="${p.step}" min="${p.min}" max="${p.max}" value="${val}" aria-label="${esc(p.label)}"><button class="reset" title="恢复基准">↺</button></div><div class="pdesc">${esc(p.description)}</div><span class="unit">${esc(p.unit||'')} · 基准 ${p.baseline}</span>`;const inp=row.querySelector('input');inp.addEventListener('input',()=>{const v=+inp.value;if(!Number.isFinite(v))return;if(Math.abs(v-p.baseline)<1e-9)delete state.flightOverrides[p.id];else state.flightOverrides[p.id]=v;row.classList.toggle('changed',state.flightOverrides[p.id]!==undefined);$('flightCount').textContent=Object.keys(state.flightOverrides).length;refreshFlightApplyStatus();});inp.addEventListener('keydown',e=>e.stopPropagation());row.querySelector('.reset').addEventListener('click',()=>{delete state.flightOverrides[p.id];inp.value=p.baseline;row.classList.remove('changed');$('flightCount').textContent=Object.keys(state.flightOverrides).length;refreshFlightApplyStatus();});w.appendChild(row);}form.appendChild(w);}$('flightCount').textContent=changed;refreshFlightApplyStatus();}
$('resetFlight').addEventListener('click',()=>{const sig=flightSignature();state.flightOverrides={};renderFlight();$('flightApplyStatus').className='hint status-err';$('flightApplyStatus').textContent=state.flightAppliedSignature?`画布改动已清空，但 ${state.flightAppliedTarget} 已写入磁盘的调校飞模仍生效；需要恢复请点「恢复库存飞模」。`:'已恢复全部基准值。';});
document.querySelectorAll('.tab').forEach(t=>t.addEventListener('click',()=>switchTab(t.dataset.tab)));
function switchTab(id){document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('active',t.dataset.tab===id));document.querySelectorAll('.panel').forEach(p=>p.classList.toggle('active',p.id==='panel-'+id));}
document.addEventListener('keydown',e=>{if(['INPUT','SELECT','TEXTAREA'].includes(e.target.tagName))return;if(e.key==='1')switchTab('markers');if(e.key==='2')switchTab('flight');if(e.key==='Escape')selectMarker(null);});

$('exportBtn').addEventListener('click',async()=>{const b=$('exportBtn');b.disabled=true;$('exportStatus').className='hint';$('exportStatus').textContent='正在校验并生成可选备份…';$('exportLinks').innerHTML='';try{const d=await post('/api/export',{name:$('exportName').value||'layout',aircraft_id:state.aircraftId,layout:state.layout,flight_overrides:state.flightOverrides});$('exportStatus').className='hint status-ok';$('exportStatus').textContent=`可选备份生成成功：${d.emitter_count} 个节点，${d.changes.length} 个飞控参数改动。只是 ZIP 备份，未写入游戏；飞控改动未生效请回第 05 步点「应用飞控改动到当前自定义模型」。`;const a=document.createElement('a');a.href=d.download;a.textContent='⬇ 下载完整 ZIP';a.style.fontWeight='700';$('exportLinks').appendChild(a);for(const f of d.links){const l=document.createElement('a');l.href=f.url;l.textContent='· '+f.name;$('exportLinks').appendChild(l);}}catch(e){$('exportStatus').className='hint status-err';$('exportStatus').textContent='导出失败：'+e.message;}finally{b.disabled=false;}});

window.__WTAE__={state,projectMarker(n){const m=state.markers.get(n);if(!m)return null;const v=m.group.position.clone().project(camera),r=canvas.getBoundingClientRect();return{x:r.left+(v.x+1)*r.width/2,y:r.top+(1-v.y)*r.height/2};}};

// ───────────── Build DAG with local Blender and stage/deploy to CDK ─────────────
function showConsole(id,text){const el=$(id);el.textContent=text||'';el.classList.toggle('show',!!text);}
$('buildBtn').addEventListener('click',async()=>{
  const btn=$('buildBtn'),mid=$('buildModelId').value.trim(),file=$('buildSourceFile').files[0]||state.loadedFile;
  if(!mid){alert('请填写输出模型 ID，例如 my_custom_aircraft。');return;}
  if(!file){alert('请选择模型源 .blend/.glb，或先在「导入自定义模型」中导入一个 GLB。');return;}
  const ext=file.name.toLowerCase().split('.').pop();if(!['glb','blend'].includes(ext)){alert('构建源只支持 .blend 或 .glb');return;}
  btn.disabled=true;$('buildStatus').className='hint';$('buildStatus').textContent=`① 上传模型源 ${file.name}（${(file.size/1048576).toFixed(1)} MB）…`;showConsole('buildLog','');$('deployStatus').textContent='';showConsole('deployLog','');$('deployBtn').disabled=true;$('checkDeployBtn').disabled=true;state.deployId=null;
  try{
    const ur=await fetch(`/api/build/upload?name=${encodeURIComponent(file.name)}&kind=${ext}`,{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:await file.arrayBuffer()});const up=await ur.json();if(!ur.ok||!up.ok)throw new Error(up.error||'源上传失败');
    $('buildStatus').textContent='② Blender 后台正在装配 helper 节点并导出 Dag4Blend DAG，请稍候（可能需要十几秒）…';
    saveToolFields();
    const d=await post('/api/build',{model_id:mid,layout:state.layout,transform:state.modelTransform,source_token:up.token,blender_path:$('blenderPath').value.trim(),blender_scripts:$('dagScriptsPath').value.trim(),texture_source_dir:$('textureSourceDir').value.trim()});
    state.buildId=d.build_id;state.buildModelId=d.model_id;state.dmVolumes=[];state.dmGeneratedVolumes=[];state.dmSizeDrafts={};state.dmGeneratedSizes={};state.dmCenterDrafts={};state.dmGeneratedCenters={};state.dmSelected=null;state.dmSizesDirty=false;state.dmPreviewShape=null;state.dmPreviewVisible=true;$('dmPreviewStatus').dataset.error='';renderDmPreview();$('deployBtn').disabled=false;const generated=(d.textures_copied||[]).filter(x=>x.generated).length;const tmsg=generated?`贴图 ${d.textures_copied.length} 个：已从 GLB 内嵌图片生成 ${generated} 个 TGA 并绑定材质`+((d.glb_texture_warnings||[]).length?`；${d.glb_texture_warnings.length} 条高级材质警告见日志`:''):`贴图 ${d.textures_copied.length} 个已收集`+(d.textures_missing.length?`／缺 ${d.textures_missing.length} 个: ${d.textures_missing.join(', ')}`:'');$('buildStatus').className='hint '+(!d.textures_missing.length?'status-ok':'status-err');$('buildStatus').textContent=`DAG 构建成功：${d.marker_count} 个 helper 节点 · ${d.export_objects} 个导出网格 · ${d.dag_size} 字节 · ${d.seconds}s · Blender ${d.blender} · ${tmsg}`;
    showConsole('buildLog',d.log_tail+'\n\n'+d.note);
  }catch(e){$('buildStatus').className='hint status-err';$('buildStatus').textContent='构建失败：'+e.message;showConsole('buildLog',e.message);}
  finally{btn.disabled=false;}
});
$('deployBtn').addEventListener('click',async()=>{
  if(!state.buildId){alert('请先生成 DAG。');return;}const btn=$('deployBtn');btn.disabled=true;$('deployStatus').className='hint';$('deployStatus').textContent='正在备份并写入 CDK 工作树…';showConsole('deployLog','');
  try{const d=await post('/api/deploy',{build_id:state.buildId,allow_create_asset_dir:$('allowCreateAssetDir').checked});state.deployId=d.deploy_id;$('deployStatus').className='hint '+(!d.warnings.length?'status-ok':'status-err');$('deployStatus').textContent=`已写入 ${d.overwritten.length} 个 LOD DAG，贴图复制 ${d.textures_copied.length} 个。${d.warnings.length?'警告：'+d.warnings.join(' '):'备份保存在 '+d.backup_dir}`;showConsole('deployLog',`模型 ID: ${d.model_id}\n目标: ${d.target_dir}\nDAG 备份: ${d.backup_dir}\n游戏运行时备份: ${d.game_runtime_backup}\nTGA 复制: ${d.textures_copied.map(t=>t.name).join(', ')||'（无）'}\n${d.texture_backup_dir?'TGA 旧文件备份: '+d.texture_backup_dir+'\n':''}${d.warnings.map(w=>'警告: '+w).join('\n')}\n\n${d.next}`);$('checkDeployBtn').disabled=false;}catch(e){$('deployStatus').className='hint status-err';$('deployStatus').textContent='部署失败：'+e.message;showConsole('deployLog',e.message);}finally{btn.disabled=false;}
});
$('checkDeployBtn').addEventListener('click',async()=>{
  if(!state.deployId)return;try{const d=await(await fetch('/api/deploy/status?deploy_id='+encodeURIComponent(state.deployId))).json();if(!d.ok)throw new Error(d.error);$('assetStatus').className='hint '+(d.updated&&d.texture_package_present?'status-ok':'status-err');$('assetStatus').textContent=d.message;const f=s=>s?`${s.size} 字节 · ${new Date(s.mtime_ns/1e6).toLocaleString()} · sha256 ${s.sha256.slice(0,12)}…`:'（不存在）';showConsole('assetLog',`导出前 .grp：${f(d.runtime_before)}\n当前 .grp：${f(d.runtime_now)}\n当前 .dxp.bin：${f(d.runtime_dxp_now)}${d.texture_package_present?'':'\n【缺少贴图包】若模型有贴图，请到 AssetViewer 导出纹理／GameRes。'}\n\n${d.message}`);}catch(e){$('assetStatus').className='hint status-err';$('assetStatus').textContent='检查失败：'+e.message;}});
$('launchViewerBtn').addEventListener('click',async()=>{try{const d=await post('/api/assetviewer/launch',{});$('assetStatus').className='hint';$('assetStatus').textContent='已请求打开 AssetViewer；请在窗口中对当前模型执行模型和纹理导出，然后回来点「检查 .grp 与 .dxp.bin」。';}catch(e){$('assetStatus').className='hint status-err';$('assetStatus').textContent='启动失败：'+e.message;}});

// ───────────── v1.21 flight model: explicit native-BLK apply (not optional backup) ─────────────
function flightTargetId(){return ($('rootTarget').value.trim()||$('buildModelId').value.trim()||$('missionModelId').value.trim());}
function flightSignature(){return JSON.stringify(Object.keys(state.flightOverrides).sort().map(k=>[k,state.flightOverrides[k]]));}
function refreshFlightApplyStatus(){
  const n=Object.keys(state.flightOverrides).length,status=$('flightApplyStatus');if(!status)return;
  if(!n){status.className='hint';status.textContent='当前没有飞控改动。编辑数字后必须点「应用飞控改动到当前自定义模型」；视觉 DAG／AssetViewer 不会携带飞控。';return;}
  if(state.flightAppliedSignature&&state.flightAppliedSignature===flightSignature()&&state.flightAppliedTarget===flightTargetId()){status.className='hint status-ok';status.textContent=`已应用到 ${state.flightAppliedTarget}：${n} 项飞控写入原生 BLK 调校飞模并绑定根配置。已回读磁盘值；仍需重启游戏并试飞确认实际体感。`;}
  else{status.className='hint status-err';status.textContent=`有 ${n} 项飞控改动尚未生效。它们目前只在浏览器里；请点击「应用飞控改动到当前自定义模型」（不是只导出可选 ZIP）。`;}
}
function markFlightDirty(){refreshFlightApplyStatus();}
$('applyFlightBtn').addEventListener('click',async()=>{
  const target=flightTargetId(),donor=state.aircraftId;if(!donor){alert('先连接游戏并读取一架库存飞机作为飞控基准。');return;}if(!target){alert('请先在第 03 步填写并保存自定义模型 ID。');return;}
  if(!Object.keys(state.flightOverrides).length){$('flightApplyStatus').className='hint status-err';$('flightApplyStatus').textContent='没有不同于基准的飞控参数改动。';return;}
  const b=$('applyFlightBtn');b.disabled=true;$('flightApplyStatus').className='hint';$('flightApplyStatus').textContent='正在把改动写入原生 BLK 调校飞模并绑定自定义根配置…';
  try{const sig=flightSignature();const d=await post('/api/flight/apply',{aircraft_id:donor,target_id:target,overrides:state.flightOverrides});state.flightAppliedSignature=sig;state.flightAppliedTarget=target;$('rootConfigText').value=d.root_text;
$('flightApplyStatus').className='hint status-ok';$('flightApplyStatus').textContent=`已应用到 ${target}：${d.changes.length} 项飞控改动 → ${PathSafeBasename(d.tuned_fm)}（${d.tuned_fm_bytes} 字节，SHA256 ${d.tuned_fm_sha256.slice(0,12)}…）并写入根配置 ${d.override_line}。磁盘回读数值一致；已备份 ${PathSafeBasename(d.backup_dir)}。验证方式：完全重启游戏并重新进入离线任务，对比实际飞行表现。若未观察到预期变化，可记录本次实际改动的参数名与 old→new 值，并配合最新 .clog 核对游戏实际加载的 fmFile。磁盘回读一致仅说明文件已正确写入，不代表游戏内已生效。`;}catch(e){$('flightApplyStatus').className='hint status-err';$('flightApplyStatus').textContent='飞控应用失败：'+e.message;}finally{b.disabled=false;}
});
$('restoreFlightBtn').addEventListener('click',async()=>{
  const target=flightTargetId();if(!target){alert('请先填写自定义模型 ID。');return;}if(!confirm('移除 '+target+' 的 fmFile 覆盖并恢复继承库存飞模？调校文件会先归档。'))return;const b=$('restoreFlightBtn');b.disabled=true;
  try{const d=await post('/api/flight/restore',{target_id:target});$('rootConfigText').value=d.root_text;state.flightAppliedSignature=null;state.flightAppliedTarget=target;$('flightApplyStatus').className='hint '+(d.restored?'status-ok':'status-err');$('flightApplyStatus').textContent=d.message+' 重启游戏后生效。';}catch(e){$('flightApplyStatus').className='hint status-err';$('flightApplyStatus').textContent='恢复失败：'+e.message;}finally{b.disabled=false;}
});

// ───────────── User-configurable local tool paths (no developer paths bundled) ─────────────
const TOOLS_KEY='wt_aircraft_editor_tool_paths_v1';
function saveToolFields(){try{localStorage.setItem(TOOLS_KEY,JSON.stringify({blender:$('blenderPath').value.trim(),scripts:$('dagScriptsPath').value.trim()}));}catch(_){}}
function restoreToolFields(){try{const v=JSON.parse(localStorage.getItem(TOOLS_KEY)||'{}');if(v.blender)$('blenderPath').value=v.blender;if(v.scripts)$('dagScriptsPath').value=v.scripts;}catch(_){}}
async function detectTools(force=false){
  $('toolsStatus').className='hint';$('toolsStatus').textContent='正在验证已保存路径并自动检测 Blender／Dag4Blend（包括转移后的新位置）…';
  try{const hadB=$('blenderPath').value.trim(),hadS=$('dagScriptsPath').value.trim();const qs=new URLSearchParams();if(hadB)qs.set('blender',hadB);if(hadS)qs.set('scripts',hadS);const d=await(await fetch('/api/tools/detect'+(qs.toString()?'?'+qs:''))).json();if(!d.ok)throw new Error(d.error||'检测失败');let replaced=[];
    if(d.blender&&(force||!hadB||d.blender_hint_valid===false)){if(hadB&&d.blender_hint_valid===false&&d.blender!==hadB)replaced.push('Blender 旧路径失效，已改用自动发现位置');$('blenderPath').value=d.blender;}
    if(d.blender_scripts&&(force||!hadS||d.scripts_hint_valid===false)){if(hadS&&d.scripts_hint_valid===false&&d.blender_scripts!==hadS)replaced.push('Dag4Blend 旧路径失效，已改用自动发现位置（含转移目录）');$('dagScriptsPath').value=d.blender_scripts;}
    const ok=!!($('blenderPath').value&&$('dagScriptsPath').value);$('toolsStatus').className='hint '+(ok?'status-ok':'status-err');
    $('toolsStatus').textContent=ok?(replaced.length?replaced.join('；')+'。':'已找到本地工具路径。')+` 当前 Blender：${$('blenderPath').value}；Dag4Blend：${$('dagScriptsPath').value}。仅保存在此浏览器和本次后端会话，不会写入发布包。`:('未完整自动检测：'+((d.notes||[]).join('；')||'请手工填写两个路径。'));
    if(ok)saveToolFields();
  }catch(e){$('toolsStatus').className='hint status-err';$('toolsStatus').textContent='自动检测失败：'+e.message;}
}
$('detectToolsBtn').addEventListener('click',async()=>{await detectTools(true);saveToolFields();});
$('forgetToolsBtn').addEventListener('click',()=>{$('blenderPath').value='';$('dagScriptsPath').value='';try{localStorage.removeItem(TOOLS_KEY);}catch(_){}$('toolsStatus').className='hint';$('toolsStatus').textContent='已清空保存的工具路径。可重新自动检测或手工填写。';});
$('blenderPath').addEventListener('change',saveToolFields);$('dagScriptsPath').addEventListener('change',saveToolFields);

// ───────────── Progress TXT export ─────────────
const PROGRESS_MODEL_EMBED_LIMIT=32*1024*1024;
function encodeModelBase64(buf){const u=new Uint8Array(buf);let s='';const chunk=0x8000;for(let i=0;i<u.length;i+=chunk)s+=String.fromCharCode.apply(null,u.subarray(i,i+chunk));return btoa(s);}
function decodeModelBase64(txt){const b=atob(txt);const u=new Uint8Array(b.length);for(let i=0;i<b.length;i++)u[i]=b.charCodeAt(i);return u.buffer;}
function progressText(){
  const now=new Date();
  const modelName=state.modelFileName||(state.modelRoot?$('modelInfo').textContent.replace('已载入：',''):'（未载入）');
  const refName=state.referenceName||(state.referenceRoot?$('referenceInfo').textContent:'（未载入）');
  const embedModel=!!(state.modelBytes&&state.modelBytes.byteLength>0&&state.modelBytes.byteLength<=PROGRESS_MODEL_EMBED_LIMIT);
  const lines=['WT Aircraft Editor — 当前编辑进度','='.repeat(58),`保存时间（本机）: ${now.toLocaleString()}  /  ISO ${now.toISOString()}`,'',
    '[1] 游戏与机型',`游戏根目录: ${state.gameDir||$('gameDir').value||'（未连接）'}`,`飞机 ID: ${state.aircraftId||'（未读取）'}`,
    `挂载预设: ${state.presetInfo?.preset||'（无／未读取）'}`,`已读取发射器候选: ${(state.allEmitters||[]).length} 个`,`尾焰/排气候选: ${(state.effectCandidates||[]).join(', ')||'（未读取）'}`,'',
    '[2] 本地模型与变换（预览）',`预览模型: ${modelName}`,`模型嵌入: ${embedModel?'是（TXT 内 base64，可自动还原）':state.modelBytes?'否（超过 32 MiB 上限，仅保存名称）':'否（当前没有已载入的 GLB）'}`,`缩放倍率: ${state.modelTransform.scale}`,
    `旋转角度 绕+X前/绕+Y左/绕+Z上: ${state.modelTransform.rot.join(', ')}`,`位移 +X前/+Y左/+Z上: ${state.modelTransform.offset.join(', ')}`,
    `参照虚影: ${refName} · opacity ${state.referenceOpacity} · visible ${state.referenceVisible}`,'',
    `[3] 挂点/特效节点布局（${Object.keys(state.layout.emitters).length} 个，坐标单位米 +X前 +Y左 +Z上）`];
  if(Object.keys(state.layout.emitters).length){lines.push('节点名\t分类\tX\tY\tZ');for(const [n,p] of Object.entries(state.layout.emitters))lines.push(`${n}\t${category(n).label}\t${p[0]}\t${p[1]}\t${p[2]}`);}else lines.push('（空白布局）');
  lines.push('','[4] 飞控修改（只列相对当前机型基准改动的字段）');let ch=0;if(state.schema)for(const g of state.schema.groups)for(const p of g.params){if(state.flightOverrides[p.id]!==undefined){ch++;lines.push(`${p.id}: ${p.path.join('.')} = ${state.flightOverrides[p.id]} ${p.unit||''} (基准 ${p.baseline})`);}}if(!ch)lines.push('（无飞控改动）');
  lines.push('','[5] 最近构建／部署与导出名称',`最近构建 ID: ${state.buildId||'（尚未构建）'}`,`最近部署 ID: ${state.deployId||'（尚未部署）'}`,`导出命名: ${$('exportName').value||'aircraft_layout'}`,'',
    '[6] 碰撞盒配置草稿（米；+X前 +Y左 +Z上；尺寸 X长/Y宽/Z高，中心 X/Y/Z）');
  if(state.dmVolumes.length){
    lines.push(`DM形状: ${state.dmPreviewShape||'（未知）'} · 外扩倍率: ${state.dmPreviewMargin??'（未知）'} · 含未写入修改: ${state.dmSizesDirty?'是':'否'}`);
    lines.push('碰撞体	X长	Y宽	Z高	X心	Y心	Z中心	手动尺寸	手动位置');
    for(const v of state.dmVolumes){const z=state.dmSizeDrafts[v.name],c=state.dmCenterDrafts[v.name];if(!z||!c)continue;const gz=state.dmGeneratedSizes[v.name]||z,gc=state.dmGeneratedCenters[v.name]||c;lines.push(`${v.name}	${z.join('	')}	${c.join('	')}	${z.some((x,i)=>Math.abs(x-gz[i])>1e-6)?'是':'否'}	${c.some((x,i)=>Math.abs(x-gc[i])>1e-6)?'是':'否'}`);}
  }else lines.push('（尚未生成／读取基础 DM，没有碰撞盒草稿）');
  lines.push('','说明: TXT 仅供备忘记载，不会自动应用；要真正生效需按界面「先看这里」的步骤导出布局、构建 DAG、部署并手动 Export GameRes。碰撞盒草稿随 TXT 保存，可在下次导入后继续编辑；真正写入仍需重新生成DM。','','--- JSON SNAPSHOT（供后续工具读取）---');
  const snap={schema:'wt_aircraft_editor_progress_v3',savedAt:now.toISOString(),gameDir:state.gameDir||$('gameDir').value||null,aircraftId:state.aircraftId,preset:state.presetInfo?.preset||null,
    allEmitters:state.allEmitters,effectCandidates:state.effectCandidates,modelFile:modelName,modelTransform:state.modelTransform,
    reference:state.referenceRoot?{name:refName,opacity:state.referenceOpacity,visible:state.referenceVisible}:null,
    emitters:state.layout.emitters,flightOverrides:state.flightOverrides,buildId:state.buildId,deployId:state.deployId,exportName:$('exportName').value||'aircraft_layout',
    modelEmbed:embedModel?{encoding:'base64',mime:'model/gltf-binary',name:modelName,size:state.modelBytes.byteLength,data:encodeModelBase64(state.modelBytes)}:null,
    dm:state.dmVolumes.length?{schema:'wt_aircraft_editor_dm_v1',model_id:state.buildModelId||null,shape:state.dmPreviewShape||'box',margin:Number(state.dmPreviewMargin??$('dmMargin').value),dirty:state.dmSizesDirty,preview_visible:state.dmPreviewVisible,generated_volumes:state.dmGeneratedVolumes,drafts:{sizes:state.dmSizeDrafts,centers:state.dmCenterDrafts}}:null};
  return lines.concat(JSON.stringify(snap,null,2)).join('\n')+'\n';
}
$('saveProgressBtn').addEventListener('click',()=>{const now=new Date(),p=n=>String(n).padStart(2,'0');const name=`wt_editor_progress_${now.getFullYear()}${p(now.getMonth()+1)}${p(now.getDate())}_${p(now.getHours())}${p(now.getMinutes())}${p(now.getSeconds())}.txt`;const blob=new Blob(['\uFEFF'+progressText()],{type:'text/plain;charset=utf-8'});const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=name;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),1000);});

async function importProgressText(text){
  const clean=String(text).replace(/^\uFEFF/,'');const pos=clean.lastIndexOf('--- JSON SNAPSHOT');if(pos<0)throw new Error('不是本编辑器保存的进度 TXT（找不到 JSON SNAPSHOT）');const brace=clean.indexOf('{',pos);if(brace<0)throw new Error('进度 TXT 的 JSON 快照缺失');
  const snap=JSON.parse(clean.slice(brace));if(!['wt_aircraft_editor_progress_v1','wt_aircraft_editor_progress_v2','wt_aircraft_editor_progress_v3'].includes(snap.schema))throw new Error('不支持的进度 TXT 格式：'+String(snap.schema));
  const em={};if(snap.emitters&&typeof snap.emitters==='object')for(const [n,p] of Object.entries(snap.emitters)){if(!/^[a-z][a-z0-9_]{0,79}$/.test(n))throw new Error('进度含非法节点名：'+n);if(!Array.isArray(p)||p.length!==3||p.some(v=>!Number.isFinite(Number(v))))throw new Error('节点坐标无效：'+n);em[n]=p.map(Number);}
  state.layout={emitters:em};state.selected=null;for(const m of state.markers.values()){markerGroup.remove(m.group);m.sphere.material.dispose();}state.markers.clear();for(const [n,p] of Object.entries(em))createMarker(n,p);renderMarkers();
  const t=snap.modelTransform||{};const num=(v,d)=>{const x=Number(v);return Number.isFinite(x)?x:d;};state.modelTransform={scale:num(t.scale,1)>0?num(t.scale,1):1,rot:Array.isArray(t.rot)&&t.rot.length===3?t.rot.map(v=>num(v,0)):[0,0,0],offset:Array.isArray(t.offset)&&t.offset.length===3?t.offset.map(v=>num(v,0)):[0,0,0]};loadTransformFields();state.restoredTransformPending=!state.modelRoot;if(state.modelRoot)applyModelTransform();
  if(snap.gameDir)$('gameDir').value=String(snap.gameDir);if(snap.aircraftId)$('aircraftId').value=String(snap.aircraftId);if(snap.exportName)$('exportName').value=String(snap.exportName);state.gameDir=snap.gameDir||state.gameDir;
  if(snap.reference&&Number.isFinite(Number(snap.reference.opacity))){state.referenceOpacity=Math.min(.8,Math.max(.03,Number(snap.reference.opacity)));$('referenceOpacity').value=state.referenceOpacity;$('referenceOpacityText').textContent=Math.round(state.referenceOpacity*100)+'%';if(state.referenceRoot)applyReferenceOpacity();}
  const overrides={};if(snap.flightOverrides&&typeof snap.flightOverrides==='object')for(const [k,v] of Object.entries(snap.flightOverrides)){if(Number.isFinite(Number(v)))overrides[k]=Number(v);}
  let flightApplied=false;if(snap.aircraftId&&state.schema&&state.aircraftId===snap.aircraftId){const valid=new Set(state.schema.groups.flatMap(g=>g.params.map(p=>p.id)));state.flightOverrides={};for(const [k,v] of Object.entries(overrides))if(valid.has(k))state.flightOverrides[k]=v;state.pendingRestore=null;flightApplied=true;if(snap.preset&&[...$('presetSelect').options].some(o=>o.value===snap.preset)){$('presetSelect').value=snap.preset;loadPresetInfo();}}else{state.flightOverrides={};state.pendingRestore=snap.aircraftId?{aircraftId:snap.aircraftId,preset:snap.preset||null,overrides}:null;}
  renderFlight();if(state.modelRoot)fitView();
  const notes=[`已还原布局 ${Object.keys(em).length} 个节点、模型变换${flightApplied?`、飞控改动 ${Object.keys(state.flightOverrides).length} 项`:''}。`];
  if(snap.buildId)state.buildId=snap.buildId;if(snap.deployId)state.deployId=snap.deployId;
  if(snap.dm){
    try{
      const dm=snap.dm;if(dm.schema!=='wt_aircraft_editor_dm_v1')throw new Error('不支持的DM快照版本');
      const allowedDmNames=['fuse_dm','engine1_dm','engine2_dm','tank1_dm','pilot_dm','wing_l_dm','wing_r_dm','gear_l_dm','gear_r_dm','gear_c_dm'];
      const vec3=(v,kind)=>{if(!Array.isArray(v)||v.length!==3||v.some(x=>!Number.isFinite(Number(x))))throw new Error(kind+' 需为三个有限数字');return v.map(Number);};
      const vols=(Array.isArray(dm.generated_volumes)?dm.generated_volumes:[]).map(v=>{if(!allowedDmNames.includes(v.name))throw new Error('未知碰撞体 '+v.name);const o={name:v.name,kind:v.kind,center:vec3(v.center,'碰撞体中心'),manual:!!v.manual,manual_size:!!v.manual_size,manual_center:!!v.manual_center};if(v.kind==='box'){o.half=vec3(v.half,'box half');if(o.half.some(x=>x<=0))throw new Error('box half must be positive');}else if(v.kind==='sphere'||v.kind==='ellipsoid'){o.radii=vec3(v.radii,'radii');if(o.radii.some(x=>x<=0))throw new Error('radii must be positive');}else throw new Error('未知碰撞形状 '+v.kind);return o;});
      if(!vols.length)throw new Error('TXT没有碰撞盒生成几何');
      const shape=String(dm.shape||'box');if(!['box','sphere','ellipsoid'].includes(shape))throw new Error('DM shape invalid');const margin=Number(dm.margin);if(!Number.isFinite(margin)||margin<.5||margin>2)throw new Error('DM margin invalid');
      if(dm.model_id)state.buildModelId=dm.model_id;state.dmPreviewShape=shape;state.dmPreviewMargin=margin;$('dmShape').value=shape;$('dmMargin').value=margin;state.dmPreviewVisible=dm.preview_visible!==false;
      adoptDmGeometry(vols,shape,margin,true);
      for(const [name,d] of Object.entries(dm.drafts?.sizes||{})){if(!allowedDmNames.includes(name)||!Array.isArray(d)||d.length!==3||d.some(x=>!Number.isFinite(Number(x))||Number(x)<=0))throw new Error('尺寸草稿无效 '+name);state.dmSizeDrafts[name]=d.map(Number);}
      for(const [name,d] of Object.entries(dm.drafts?.centers||{})){if(!allowedDmNames.includes(name)||!Array.isArray(d)||d.length!==3||d.some(x=>!Number.isFinite(Number(x))))throw new Error('位置草稿无效 '+name);state.dmCenterDrafts[name]=d.map(Number);}
      applyDmSizeDrafts();for(const v of state.dmVolumes)applyDmManualFlags(v);
      const changed=state.dmVolumes.some(v=>v.manual);state.dmSizesDirty=!!dm.dirty&&changed;renderDmPreview(true);
      notes.push(`已从 TXT 恢复 ${state.dmVolumes.length} 个碰撞盒的尺寸与中心草稿（${shape}，外扩 ${margin}×${changed?'，含手动配置':''}）；可在第08步继续编辑并重新生成 DM。`);
    }catch(dmErr){notes.push('TXT 碰撞盒配置恢复失败：'+dmErr.message);}
  }
  let modelAutoRestored=false;
  if(snap.modelEmbed){
    try{
      const em=snap.modelEmbed;if(em.encoding!=='base64'||typeof em.data!=='string')throw new Error('不支持的嵌入编码');
      const nm=String(em.name||snap.modelFile||'restored_model.glb');if(!nm.toLowerCase().endsWith('.glb'))throw new Error('嵌入模型不是 GLB');
      if(!Number.isFinite(Number(em.size))||Number(em.size)>PROGRESS_MODEL_EMBED_LIMIT)throw new Error('嵌入模型超过 32 MiB 上限');
      const buf=decodeModelBase64(em.data);if(buf.byteLength!==Number(em.size))throw new Error('嵌入模型长度校验不一致');
      const magic=new Uint8Array(buf,0,Math.min(4,buf.byteLength));if(magic.length<4||magic[0]!==0x67||magic[1]!==0x6c||magic[2]!==0x54||magic[3]!==0x46)throw new Error('不是 glTF 二进制文件');
      state.modelBytes=buf;state.loadedFile=new File([buf],nm,{type:'model/gltf-binary'});state.restoredTransformPending=true;setLoading(true,'正在自动导入 TXT 内嵌模型…');
      await new Promise((resolve,reject)=>{new GLTFLoader().parse(buf,'',g=>{onGltf(g,nm);resolve();},e=>{setLoading(false);reject(new Error(e?.message||String(e)));});});
      modelAutoRestored=true;notes.push(`已从 TXT 内嵌数据自动导入模型 ${nm}（${em.size} 字节，无需重新选择文件）。`);
    }catch(emErr){state.restoredTransformPending=!state.modelRoot;setLoading(false);notes.push('TXT 内嵌模型自动导入失败：'+emErr.message+'；可手工选择 GLB。');}
  }

  if(snap.aircraftId&&!flightApplied)notes.push(`飞控／预设 ${overrides?Object.keys(overrides).length:0} 项待恢复：请连接游戏后读取飞机 ${snap.aircraftId}，工具会自动应用。`);
  if(snap.modelFile&&snap.modelFile!=='（未载入）'&&!modelAutoRestored&&!snap.modelEmbed)notes.push('这份 TXT 未内嵌模型二进制，请重新选择 '+snap.modelFile+'（模型变换已保留并会作用于新载入模型）。');
  if(snap.modelEmbed)notes.push('此 TXT 含可移植的 GLB 预览模型（base64）。');
  if(snap.reference)notes.push('实机参照的虚影文件未存入 TXT：请重新选择参照模型。');
  $('progressStatus').className='hint status-ok';$('progressStatus').textContent=notes.join(' ');return snap;
}
$('progressFile').addEventListener('change',async e=>{const f=e.target.files[0];if(!f)return;try{await f.text().then(importProgressText);}catch(err){$('progressStatus').className='hint status-err';$('progressStatus').textContent='TXT 导入失败：'+err.message;}finally{e.target.value='';}});
// ───────────── v1.7 offline test-mission generator (local templates only) ─────────────
async function loadMissionTemplates(){
  try{const r=await fetch('/api/missions/templates'),d=await r.json();if(!r.ok||!d.ok)throw new Error(d.error||'模板读取失败');state.missionTemplates=d.templates||[];const s=$('missionTemplate');const prev=s.value;s.innerHTML='';if(!d.templates.length){s.innerHTML='<option value="">没有发现模板</option>';s.disabled=true;$('missionTemplateInfo').className='hint status-err';$('missionTemplateInfo').textContent='没有可用任务模板；请确认编辑器包完整（presets/missions）。';return;}const built=d.templates.filter(t=>t.builtin),local=d.templates.filter(t=>!t.builtin);for(const t of d.templates){const o=new Option(`${t.builtin?'内置 · 自包含':'本机'} · ${t.airborne?'空中':'地面'} · ${t.loc_name} · ${t.rel}（蓝本机型 ${t.model}）`,t.rel);s.appendChild(o);}if(prev&&[...s.options].some(o=>o.value===prev))s.value=prev;s.disabled=false;$('missionTemplateInfo').className='hint status-ok';$('missionTemplateInfo').textContent=`可用模板：内置 ${built.length} 个，本机 ${local.length} 个。${built.length?'内置基础模板随编辑器分发，不依赖本机 UserMissions，也不依赖任何自制载具。':''}${local.length?' 本机模板仅在内存读取作为可选蓝本。':''}`;}catch(e){$('missionTemplateInfo').className='hint status-err';$('missionTemplateInfo').textContent='读取模板失败：'+e.message+(state.gameDir||$('gameDir').value?'':'（内置模板列表通常不需要连接游戏）');}
}
$('refreshMissions').addEventListener('click',loadMissionTemplates);
$('connectBtn').addEventListener('click',()=>{let n=0;const h=setInterval(()=>{if(!$('loadAircraftBtn').disabled){clearInterval(h);loadMissionTemplates();}else if(++n>40)clearInterval(h);},250);});
$('missionWeapon').addEventListener('change',e=>{e.target.dataset.edited='1';});
$('createMissionBtn').addEventListener('click',async()=>{
  const btn=$('createMissionBtn');const tpl=$('missionTemplate').value;const mid=$('missionModelId').value.trim()||$('buildModelId').value.trim();let name=$('missionName').value.trim();let disp=$('missionDisplayName').value.trim();let weapon=$('missionWeapon').value.trim()||state.presetInfo?.preset||'';
  if(!tpl){alert('请先选择一个可用模板（内置模板无需连接游戏即可列出，但写任务仍须连接游戏根目录）。');return;}if(!mid){alert('请填写玩家机型 ID（也可先填「04」的输出模型 ID）。');return;}if(!name)name=mid+'_test_flight';if(!disp)disp=`[${mid}] Offline Test Flight`;if(!weapon){alert('请填写玩家武器预设，例如当前飞机的某个预设名。');return;}
  btn.disabled=true;$('missionStatus').className='hint';$('missionStatus').textContent='正在从模板生成新任务文件（不修改模板）…';showConsole('missionLog','');
  try{const d=await post('/api/missions/create',{template_rel:tpl,mission_name:name,display_name:disp,model_id:mid,weapon,air_spawn:$('missionAirSpawn').checked,overwrite:$('missionOverwrite').checked});state.lastReleaseMission={mission_rel:d.mission_rel,model_id:d.model_id};$('missionStatus').className='hint '+(d.warnings.length?'status-err':'status-ok');$('missionStatus').textContent=d.warnings.length?`任务文件已生成，但还有 ${d.warnings.length} 条警告（见下）。`:'试飞任务已生成。重启或回主菜单「用户任务 / User Missions」选择它，仅离线本地测试。';showConsole('missionLog',`新任务文件: ${d.target}\n显示名: ${d.display_name}\n机型 ID: ${d.model_id}\n武器预设: ${d.weapon}\n空中出生: ${d.air_spawn}\n模板(未修改): ${d.template_rel} [${d.template_source==='built-in'?'编辑器内置自包含模板':'本机模板'}]\n${d.backup_path?'旧任务备份: '+d.backup_path+'\n':''}${d.warnings.map(w=>'警告: '+w).join('\n')}\n\n${d.next}`);}catch(e){$('missionStatus').className='hint status-err';$('missionStatus').textContent='创建任务失败：'+e.message;showConsole('missionLog',e.message);}finally{btn.disabled=false;}
});
setTimeout(loadMissionTemplates,300);
// ───────────── v1.8 root-config inheritance editor / GitHub importer ─────────────
$('rootTemplateBtn').addEventListener('click',async()=>{
  try{const donor=$('rootDonor').value.trim()||$('aircraftId').value.trim();let target=$('rootTarget').value.trim()||$('buildModelId').value.trim();if(!donor){alert('请填写继承来源的库存机 ID（可先在上方读取该机）');return;}if(!target){alert('请填写目标模型 ID（可在上方「04」输出模型 ID 中填写）');return;}const r=await fetch('/api/root_config/template?'+new URLSearchParams({aircraft_id:donor,target_id:target}));const d=await r.json();if(!r.ok||!d.ok)throw new Error(d.error||'模板生成失败');$('rootConfigText').value=d.text;state.rootConfigMode='inherit';$('rootConfigStatus').className='hint';$('rootConfigStatus').textContent=`已生成继承 ${donor} → 外观 ${target} 的模板。此文件在根配置层面继承其飞模／系统／武器槽；不会复制缺失资源包。`; }catch(e){$('rootConfigStatus').className='hint status-err';$('rootConfigStatus').textContent='生成模板失败：'+e.message;}
});
$('rootApplyModelBtn').addEventListener('click',()=>{let target=$('rootTarget').value.trim()||$('buildModelId').value.trim();if(!target){alert('请先填目标模型 ID');return;}let t=$('rootConfigText').value;let n=0;t=t.replace(/^([ \t]*(?:"?@override:model"?[ \t]*:t|model[ \t]*:t)[ \t]*=[ \t]*)"[^"]*"/gm,(m,p)=>{n++;return p+'"'+target+'"';});$('rootConfigText').value=t;$('rootConfigStatus').className=n?'hint status-ok':'hint status-err';$('rootConfigStatus').textContent=n?`已把 ${n} 处 model 字段改为目标 ID ${target}；尚未保存。`:'没找到 model:t 或 "@override:model":t 字段，请检查文本格式。';});
async function saveRootConfigToGame(){
  const target=$('rootTarget').value.trim()||$('buildModelId').value.trim();if(!target){alert('请填写目标模型 ID。');return {ok:false,error:'未填写目标模型 ID'};}
  try{$('rootConfigStatus').className='hint';$('rootConfigStatus').textContent='正在备份并写入根配置…';const d=await post('/api/root_config/save',{target_id:target,text:$('rootConfigText').value,donor_id:state.rootConfigMode==='inherit'?($('rootDonor').value.trim()||$('aircraftId').value.trim()):''});const g=d.dependencies||{};
    // A missing runtime .grp is a later loading dependency, never a failed write.
    // Keep the write status green so a normal early save is not mistaken as blocked.
    $('rootConfigStatus').className='hint status-ok';const warn=d.warnings.length?' 后续依赖提醒（不影响本次已写入）：'+d.warnings.join(' '):' 运行资源已齐全。';const text=`✓ 根配置已独立写入 ${d.target}（${d.bytes} 字节，SHA256 ${d.sha256.slice(0,12)}…）${d.backup?'；旧文件备份在 '+d.backup:''}。写入不需要先有 .grp／CDK。当前：.grp ${g.runtime_grp_present?'已有':'尚未导出'}；.dxp.bin ${g.runtime_dxp_present?'已有':'尚未导出'}；CDK 目标目录 ${g.cdk_target_present?'已有':'尚未创建'}。${warn}`; $('rootConfigStatus').textContent=text;return {ok:true,d,text};}catch(e){$('rootConfigStatus').className='hint status-err';$('rootConfigStatus').textContent='保存失败：'+e.message;return {ok:false,error:e.message};}
}
$('rootSaveBtn').addEventListener('click',()=>{saveRootConfigToGame();});
$('postExportRootBtn').addEventListener('click',async()=>{const b=$('postExportRootBtn');b.disabled=true;$('postExportRootStatus').className='hint';$('postExportRootStatus').textContent='正在把当前根配置写入游戏…';try{const r=await saveRootConfigToGame();if(r.ok){$('postExportRootStatus').className='hint status-ok';$('postExportRootStatus').textContent='✓ 导出后根配置保存／更新成功。'+r.text;}else{$('postExportRootStatus').className='hint status-err';$('postExportRootStatus').textContent='根配置保存失败：'+r.error;}}finally{b.disabled=false;}});
$('githubDownloadBtn').addEventListener('click',async()=>{const url=$('githubRootUrl').value.trim();if(!url){alert('请粘贴 GitHub 上的配置文件链接');return;}const btn=$('githubDownloadBtn');btn.disabled=true;$('githubStatus').className='hint';$('githubStatus').textContent='正在从 GitHub 读取纯文本（可能需要几十秒）…';try{const d=await post('/api/root_config/download',{url});$('rootConfigText').value=d.text;state.rootConfigMode='github';$('githubStatus').className='hint '+(!d.warnings.length?'status-ok':'status-err');$('githubStatus').textContent=`已下载 ${d.bytes} 字节 · SHA256 ${d.sha256.slice(0,12)}… · 缓存 ${d.saved_to}。仅载入编辑框，未安装。`+(d.warnings.length?' '+d.warnings.join(' '):'');}catch(e){$('githubStatus').className='hint status-err';$('githubStatus').textContent='GitHub 下载失败：'+e.message;}finally{btn.disabled=false;}});
// ───────────── v1.10 same-source basic collision DAG reuse ─────────────
async function loadDmTemplates(){
  try{const d=await(await fetch('/api/dm/templates')).json();if(!d.ok)return;const s=$('dmTemplate');const prev=s.value;s.innerHTML='';if(!d.templates.length){s.innerHTML='<option value="">没有找到含 _dm.dag 的自定义模型</option>';s.disabled=true;$('dmReuseStatus').textContent='本机自定义模型目录里暂未发现现成 DM。可用原项目 DM 导入，或之后重新生成。';return;}for(const t of d.templates){const o=document.createElement('option');o.value=t.id;o.textContent=`${t.id} · ${t.name} · ${t.size} 字节 · ${t.sha256.slice(0,10)}…`;s.appendChild(o);}s.disabled=false;if(prev&&[...s.options].some(o=>o.value===prev))s.value=prev;$('dmReuseStatus').textContent=`已发现 ${d.templates.length} 个已有 DM 的模型；选择与目标同源的模板。`;}catch(e){$('dmReuseStatus').textContent='读取 DM 模板失败：'+e.message;}
}
$('refreshDmTemplatesBtn').addEventListener('click',loadDmTemplates);
$('reuseDmBtn').addEventListener('click',async()=>{
  const tpl=$('dmTemplate').value,target=$('buildModelId').value.trim();if(!tpl){alert('请先选择已有 DM 的模板模型。');return;}if(!target){alert('请在上方填写输出模型 ID（即需要补 DM 的自定义模型）。');return;}if(!$('dmConfirmSame').checked){alert('请先勾选确认目标与模板同源几何／相同变换。');return;}
  try{$('dmReuseStatus').className='hint';$('dmReuseStatus').textContent='正在校验并复制基础 DM…';const d=await post('/api/dm/reuse',{target_id:target,template_id:tpl,confirm_same_source:true,overwrite:$('dmOverwrite').checked});$('dmReuseStatus').className='hint '+(!d.warnings?.length?'status-ok':'status-err');$('dmReuseStatus').textContent=(d.unchanged?`目标 ${target} 已有相同 DM，无需复制。`:`已把模板 ${tpl} 的 ${PathSafeBasename(d.target)} 复制到 ${d.target}`)+(d.backup?`；旧 DM 备份在 ${d.backup}`:'')+'。'+(d.warnings?.join(' ')||'')+' '+d.next;}catch(e){$('dmReuseStatus').className='hint status-err';$('dmReuseStatus').textContent='复用失败：'+e.message;}});
function PathSafeBasename(p){return String(p).split(/[\\/]/).pop();}
const clipAxes=['X','Y','Z'],clipKeys=['L','R','C'];
function fillClipFields(clips){
  if(!clips)return;
  for(const k of clipKeys)for(let j=0;j<3;j++)$('clip'+k+clipAxes[j]).value=Number(clips[k][j]).toFixed(3).replace(/\.?0+$/,'').replace(/\.$/,'');
  syncTouchdownFromFields(true);
  $('clipStatus').textContent=`已填入着地点：左轮 [${clips.L.map(x=>x.toFixed(2)).join(', ')}]，右轮 [${clips.R.map(x=>x.toFixed(2)).join(', ')}]，中心轮 [${clips.C.map(x=>x.toFixed(2)).join(', ')}]（模型坐标，米）。修改后如需写入已有目标 DM，须勾选备份替换再生成。`;
}
$('clearClipFieldsBtn').addEventListener('click',()=>{for(const k of clipKeys)for(const a of clipAxes)$('clip'+k+a).value='';$('clipStatus').textContent='已清空。下次生成将使用按当前构建源自动计算的前三点建议。';});
$('generateDmBtn').addEventListener('click',async()=>{
  if(!state.buildId){alert('请先在「06 生成视觉 DAG」里用当前模型源完成一次视觉 DAG 构建，再自动生成包围盒 DM。');return;}
  let clips={};
  try{for(const k of clipKeys){const v=clipAxes.map(a=>$('clip'+k+a).value.trim());if(v.some(x=>x!=='')&&v.some(x=>x===''))throw new Error('左轮 L／右轮 R／中心轮 C 的 X、Y、Z 要么全部填写，要么全部留空使用自动建议。');if(v.every(x=>x!=='')){clips[k]=v.map(Number);if(clips[k].some(x=>!Number.isFinite(x)))throw new Error('着地点 '+k+' 含无效数字。');}}}catch(e){$('dmGenerateStatus').className='hint status-err';$('dmGenerateStatus').textContent=e.message;return;}
  const b=$('generateDmBtn');b.disabled=true;$('dmGenerateStatus').className='hint';$('dmGenerateStatus').textContent='Blender 正在按当前构建源几何与着地点生成基础 DM；若未勾选替换已有不同 DM，只生成候选并返回建议坐标…';
  try{const d=await post('/api/dm/generate',{build_id:state.buildId,shape:$('dmShape').value,margin:Number($('dmMargin').value),overwrite:$('dmShapeOverwrite').checked,clips,box_sizes:Object.keys(state.dmSizeDrafts).length?Object.fromEntries(Object.entries(state.dmSizeDrafts).map(([k,v])=>[k,v.map(Number)])):{},box_centers:Object.keys(state.dmCenterDrafts).length?Object.fromEntries(Object.entries(state.dmCenterDrafts).map(([k,v])=>[k,v.map(Number)])):{},blender_path:$('blenderPath').value.trim(),blender_scripts:$('dagScriptsPath').value.trim()});fillClipFields(d.clips);if(d.volumes?.length){state.dmPreviewVisible=true;$('dmPreviewStatus').dataset.error='';adoptDmGeometry(d.volumes,d.shape,d.margin);}$('dmGenerateStatus').className='hint '+(d.installed||d.sha256&&d.target&&d.shape?'status-ok':'status-err');const how=d.installed?`已写入 ${d.target}`:`目标已有不同 DM，未替换；候选在 ${d.candidate}`;$('dmGenerateStatus').textContent=`已生成 ${d.shape} · fuse_dm／引擎／油箱／驾驶员／机翼／起落架等代理部件 + _Clip* · ${how}${d.backup?'；旧 DM 备份 '+d.backup:''}。范围 ${d.bounds.size.map(x=>x.toFixed(2)).join(' × ')}（外扩 ${d.margin}）。着地点来源：${d.clip_source==='custom'?'自定义坐标':'自动前三点建议'}。${d.warnings.join(' ')} ${d.next}`;if(d.installed||d.backup)loadDmTemplates();}catch(e){$('dmGenerateStatus').className='hint status-err';$('dmGenerateStatus').textContent='基础 DM 生成失败：'+e.message;}finally{b.disabled=false;}
});
// ───────────── v1.20 onboarding external resource links (prefilled, browser-local overrides) ─────────────
const RESOURCE_LINKS_KEY='wt_aircraft_editor_resource_links_v1';
const DEFAULT_EXTERNAL_LINKS={
  linkBlender:'https://www.blender.org/download/lts/',
  linkDag4Blend:'https://github.com/GaijinEntertainment/DagorEngine/tree/master/_docs/source/dagor-tools/addons/blender/dag4blend',
  linkAssetExplorer:'https://github.com/NotNekroz/wt-asset-explorer',
  linkDatamine:'https://github.com/gszabi99/War-Thunder-Datamine',
  linkDatamineFM:'https://github.com/gszabi99/War-Thunder-Datamine/tree/master/aces.vromfs.bin_u/gamedata/flightmodels',
  linkCdk:'https://wiki.warthunder.com/cdk_history',
  linkLive:'https://live.warthunder.com/'
};
const DEFAULT_GITHUB_SAMPLE_URL='https://github.com/gszabi99/War-Thunder-Datamine/blob/master/aces.vromfs.bin_u/gamedata/flightmodels/f_15ex.blkx';
function saveExternalLinks(){try{const o={};for(const id of Object.keys(DEFAULT_EXTERNAL_LINKS))o[id]=$(id).value.trim();localStorage.setItem(RESOURCE_LINKS_KEY,JSON.stringify(o));$('linksStatus').className='hint status-ok';$('linksStatus').textContent='外部链接已保存在本浏览器。';}catch(_){$('linksStatus').className='hint status-err';$('linksStatus').textContent='浏览器不允许保存链接覆盖；当前页面内仍可打开它们。';}}
function restoreExternalLinks(){try{const o=JSON.parse(localStorage.getItem(RESOURCE_LINKS_KEY)||'{}');for(const id of Object.keys(DEFAULT_EXTERNAL_LINKS)){$(id).value=(typeof o[id]==='string'&&o[id].trim())?o[id].trim():DEFAULT_EXTERNAL_LINKS[id];}}catch(_){for(const [id,v] of Object.entries(DEFAULT_EXTERNAL_LINKS))$(id).value=v;}$('linksStatus').className='hint';$('linksStatus').textContent='已载入预填链接。GitHub 根配置示例：'+DEFAULT_GITHUB_SAMPLE_URL;}
function openExternalLink(id){const src=$(id);try{const u=new URL(src.value.trim());if(u.protocol!=='https:')throw new Error('只允许 https 链接');window.open(u.href,'_blank','noopener,noreferrer');$('linksStatus').className='hint';$('linksStatus').textContent='已在新标签页请求打开：'+u.hostname+LINK_TARGET_SUFFIX(id);}catch(e){$('linksStatus').className='hint status-err';$('linksStatus').textContent='链接无效：'+e.message;}}
function LINK_TARGET_SUFFIX(id){return id==='linkBlender'?'（下载后安装，编辑器不捆绑 Blender）':id==='linkDatamineFM'?'（.blkx 常是 JSON，仅供查结构，导入前检查格式）':'';}
for(const id of Object.keys(DEFAULT_EXTERNAL_LINKS)){$(id).addEventListener('change',saveExternalLinks);document.querySelector(`.open-ext[data-for="${id}"]`).addEventListener('click',()=>openExternalLink(id));}
$('resetExternalLinks').addEventListener('click',()=>{try{localStorage.removeItem(RESOURCE_LINKS_KEY);}catch(_){}restoreExternalLinks();$('linksStatus').className='hint status-ok';$('linksStatus').textContent='已恢复出厂预填链接。';});
$('fillGithubExample').addEventListener('click',()=>{$('githubRootUrl').value=DEFAULT_GITHUB_SAMPLE_URL;$('linksStatus').className='hint status-ok';$('linksStatus').textContent='已把 Datamine GitHub 配置示例填入第 03 步的 GitHub 输入框；它是 .blkx 文本，仅用于查看/下载示例，未必可直接用作根配置。';});

// ───────────── v1.20 read-only preflight UI, automatic on entering step 10 ─────────────
let preflightBusy=false;
async function runPreflight(showBusy=true){
  if(preflightBusy)return;
  const model=$('buildModelId').value.trim()||$('rootTarget').value.trim()||$('missionModelId').value.trim();
  if(!model){$('preflightSummary').className='hint status-err';$('preflightSummary').textContent='尚未填写自定义模型 ID。请先在第 03／06 步填写，再回本页运行。';$('preflightChecks').innerHTML='';return;}
  preflightBusy=true;$('preflightRunBtn').disabled=true;$('preflightSummary').className='hint';$('preflightSummary').textContent='正在只读检查所需内容…';if(!showBusy)$('preflightChecks').innerHTML='';
  try{
    const d=await post('/api/preflight',{model_id:model,build_id:state.buildId||'',weapon:$('missionWeapon').value.trim()||state.presetInfo?.preset||'',mission_rel:state.lastReleaseMission?.mission_rel||'',flight_override_count:Object.keys(state.flightOverrides).length,flight_applied:!!(state.flightAppliedSignature&&state.flightAppliedSignature===flightSignature()&&state.flightAppliedTarget===model)});state.lastPreflight=d;
    $('preflightSummary').className='hint preflight-summary '+(d.ready?'status-ok':'status-err');$('preflightSummary').textContent=`${d.ready?'✅ READY':'❌ NOT READY'} · ${d.summary}（通过 ${d.counts.pass}／提示 ${d.counts.warn}／失败 ${d.counts.fail}）`;
    const icons={pass:'PASS',warn:'WARN',fail:'FAIL'};
    $('preflightChecks').innerHTML=d.checks.map(c=>`<div class="checkitem ${esc(c.state)}"><span class="badge">${icons[c.state]||c.state}</span><b>${esc(c.label)}</b><span class="detail">${esc(c.detail||'')}</span>${c.fix?`<span class="fix">处理建议：${esc(c.fix)}</span>`:''}</div>`).join('');
  }catch(e){$('preflightSummary').className='hint status-err';$('preflightSummary').textContent='预检请求失败：'+e.message;}
  finally{preflightBusy=false;$('preflightRunBtn').disabled=false;}
}
$('preflightRunBtn').addEventListener('click',()=>runPreflight(true));

// ───────────── v1.13 guided page-by-page workflow ─────────────
const wizardSteps=[
  {id:'intro',label:'00 开始之前 · 材料、工具与外部链接',els:['welcomeCard']},
  {id:'model',label:'01 导入模型与可选参照',els:['modelCard','refCard']},
  {id:'connect',label:'02 连接游戏 · 一次读取根配置／飞控／挂载',els:['connectCard']},
  {id:'root',label:'03 根配置继承、模型命名与保存',els:['rootCard']},
  {id:'markers',label:'04 挂载点与尾焰节点',els:['panel-markers'],tab:'markers'},
  {id:'flight',label:'05 飞控参数',els:['panel-flight'],tab:'flight'},
  {id:'build',label:'06 生成视觉 DAG（Blender + Dag4Blend）',els:['buildCard']},
  {id:'deploy',label:'07 备份并写入 CDK 工作树',els:['deployCard']},
  {id:'dm',label:'08 准备碰撞 DM（复用或自动生成）',els:['dmCard']},
  {id:'asset',label:'09 AssetViewer 导出与运行资源检查',els:['assetCard']},
  {id:'preflight',label:'10 发布前自动检查（只读）',els:['preflightCard']},
  {id:'mission',label:'11 创建试飞任务与导出发布 ZIP',els:['missionCard']},
  {id:'export',label:'12 进度备份／外部流程包（可选）',els:['exportCard']}
];
let wizardIndex=0;
function initWizard(){
  const pages=$('wizardPages'),sel=$('wizardSelect'),guide=document.querySelector('details.workflow');
  wizardSteps.forEach((st,i)=>{
    const pg=document.createElement('div');pg.className='wizard-page';pg.id='wizard-page-'+i;
    for(const id of st.els){const el=$(id);if(el)pg.appendChild(el);}
    if(i===0&&guide)pg.appendChild(guide);pages.appendChild(pg);const o=document.createElement('option');o.value=i;o.textContent=st.label;sel.appendChild(o);
  });
  function goWizard(i){
    wizardIndex=Math.max(0,Math.min(wizardSteps.length-1,Number(i)||0));const st=wizardSteps[wizardIndex];
    document.querySelectorAll('.wizard-page').forEach((p,j)=>p.classList.toggle('active',j===wizardIndex));
    sel.value=wizardIndex;$('wizardCount').textContent=`步骤 ${wizardIndex+1} / ${wizardSteps.length}`;$('wizardBar').style.width=((wizardIndex+1)/wizardSteps.length*100)+'%';
    $('wizardPrev').disabled=wizardIndex===0;$('wizardNext').disabled=wizardIndex===wizardSteps.length-1;
    if(st.tab)switchTab(st.tab);updateTouchdownVisibility(st.els.includes('dmCard'));if(st.id==='dm'&&state.buildId&&!state.dmFromSnapshot)loadDmPreview(false);if(st.id==='preflight')runPreflight(false);
    document.querySelector('.sidebar').scrollTop=0;
  }
  sel.addEventListener('change',()=>goWizard(Number(sel.value)));
  $('wizardPrev').addEventListener('click',()=>goWizard(wizardIndex-1));
  $('wizardNext').addEventListener('click',()=>goWizard(wizardIndex+1));
  goWizard(0);
window.__WTAE__.goWizard=goWizard;window.__WTAE__.runPreflight=runPreflight;window.__WTAE__.renderDmPreview=renderDmPreview;window.__WTAE__.loadDmPreview=loadDmPreview;window.__WTAE__.adoptDmGeometry=adoptDmGeometry;window.__WTAE__.dmPreviewInfo=()=>({count:dmPreviewGroup.children.length,visible:dmPreviewGroup.visible,selected:state.dmSelected,gizmoChildren:dmGizmoGroup.children.length,gizmoHandles:dmGizmoGroup.children.filter(o=>o.userData&&o.userData.dmTool).length,center:state.dmSelected?state.dmCenterDrafts[state.dmSelected]:null,size:state.dmSelected?state.dmSizeDrafts[state.dmSelected]:null,dirty:state.dmSizesDirty,dragging:dmDragging?{mode:dmDragging.mode,axis:dmDragging.axis}:null,gizmoScreen:dmGizmoGroup.children.filter(o=>o.userData&&o.userData.dmTool).map(o=>{const p=dmProjectWorld(o.position);return{tool:o.userData.dmTool,axis:o.userData.axis,sign:o.userData.sign||0,x:p.x,y:p.y}})});window.__WTAE__.dmProjectOriginal=p=>dmProjectWorld(toT(p));window.__WTAE__.projectTouchdown=k=>{const h=state.touchdownHandles.get(k);if(!h||!h.group.visible)return null;const v=h.group.position.clone().project(camera),r=canvas.getBoundingClientRect();return{x:r.left+(v.x+1)*r.width/2,y:r.top+(1-v.y)*r.height/2};};
}
$('directExportBtn').addEventListener('click',async()=>{
  const btn=$('directExportBtn'),tpl=$('missionTemplate').value,tobj=(state.missionTemplates||[]).find(x=>x.rel===tpl)||{};
  if(!tpl){alert('请先选择一个内置或本机模板。');return;}
  const mid=$('missionModelId').value.trim()||$('buildModelId').value.trim()||tobj.model||'';
  let name=$('missionName').value.trim()||mid+'_test_flight';let disp=$('missionDisplayName').value.trim()||`[${mid}] Offline Test Flight`;let weapon=$('missionWeapon').value.trim()||state.presetInfo?.preset||tobj.weapon||'';
  if(!mid){alert('请填写玩家模型 ID。使用内置模板示例时可用默认库存机；发布自制模型时请填你的自定义 ID（例如 my_fighter）。');return;}
  btn.disabled=true;$('directReleaseStatus').className='hint';$('directReleaseStatus').textContent='正在从模板直接生成任务并在内存中打包运行时、根配置和依赖 ZIP（不会写入游戏任务目录）…';$('directReleaseLinks').innerHTML='';
  try{const d=await post('/api/release/export_direct',{template_rel:tpl,mission_name:name,display_name:disp,model_id:mid,weapon,air_spawn:$('missionAirSpawn').checked});state.lastDirectRelease=d;$('directReleaseStatus').className='hint status-ok';
    $('directReleaseStatus').textContent=`✅ 已直接导出 ${d.filename} · ${d.size} 字节 · SHA256 ${d.sha256.slice(0,16)}… · 含 ${d.files.length} 个文件。任务在内存生成并写入 ZIP；游戏 UserMissions 未被创建／修改。${d.warnings?.length?' 注意：'+d.warnings.join(' '):''}`;
    const a=document.createElement('a');a.href=d.download_url;a.download=d.filename;a.textContent='↓ 下载直接导出的 '+d.filename;a.target='_blank';a.style.fontWeight='700';$('directReleaseLinks').appendChild(a);
    showConsole('missionLog',`直接导出 ZIP（未生成游戏内任务）\n模板: ${d.template_rel}\n显示名: ${disp}\n模型 ID: ${d.model_id}\n武器预设: ${weapon}\n\n包内文件:\n${d.files.map(x=>'  '+x).join('\n')}\n\n${d.warnings.map(x=>'注意: '+x).join('\n')}`);
  }catch(e){$('directReleaseStatus').className='hint status-err';$('directReleaseStatus').textContent='直接导出失败：'+e.message;showConsole('missionLog','直接导出失败：'+e.message);}finally{btn.disabled=false;}
});
// Keep the naming set in the root-config page synchronized with build/mission IDs.
$('rootTarget').addEventListener('input',()=>{const v=$('rootTarget').value.trim();if(v){$('buildModelId').value=v;if(!$('missionModelId').value.trim())$('missionModelId').value=v;}});
$('buildModelId').addEventListener('input',()=>{const v=$('buildModelId').value.trim();if(v&&$('rootTarget').value.trim()!==v)$('rootTarget').value=v;});
restoreToolFields();detectTools(false);restoreExternalLinks();
initWizard();
window.__WTAE__.progressText=progressText;window.__WTAE__.importProgressText=importProgressText;
renderMarkers();renderFlight();fitView();
fetch('/api/status').then(r=>r.json()).then(d=>{if(d.connected){populateCatalog(d.aircraft);$('gameDir').value=d.game_dir;$('gameStatus').textContent=`已连接 · ${d.aircraft_count} 架飞机 · 数据只在内存中按需读取`;$('gameStatus').className='hint mono status-ok';$('loadAircraftBtn').disabled=false;if(d.cdk_dir)$('cdkDir').value=d.cdk_dir;setStatus(`已连接游戏资源（${d.aircraft_count} 架飞机） · 尚未载入模型`,'');loadMissionTemplates();}}).catch(()=>{});
