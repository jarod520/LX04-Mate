import assert from 'node:assert/strict';
import http from 'node:http';
const [port, address, deviceAddress, uninterrupted] = process.argv.slice(2);
const base = `http://127.0.0.1:${port}/api/v0`;
const request = async (path, method='GET', body) => {
  const response = await fetch(`${base}/${path}`, {method, headers:{'Content-Type':'application/json'}, body:JSON.stringify(body), signal:AbortSignal.timeout(55000)});
  if (!response.ok) throw Error(`${method} ${path} ${response.status} ${await response.text()}`);
  return response;
};
const waitFor = async (condition, timeout) => {
  const deadline = Date.now()+timeout;
  do { const found = await condition(); if (found) return found; await new Promise(resolve=>setTimeout(resolve,250)); } while (Date.now()<deadline);
  throw Error('Timed out waiting for '+condition.name);
};
const bytes = Buffer.alloc(44+32000*16);
bytes.write('RIFF'); bytes.writeUInt32LE(bytes.length-8,4); bytes.write('WAVEfmt ',8); bytes.writeUInt32LE(16,16); bytes.writeUInt16LE(1,20); bytes.writeUInt16LE(1,22); bytes.writeUInt32LE(16000,24); bytes.writeUInt32LE(32000,28); bytes.writeUInt16LE(2,32); bytes.writeUInt16LE(16,34); bytes.write('data',36); bytes.writeUInt32LE(bytes.length-44,40);
for(let i=0;i<16000*16;i++) bytes.writeInt16LE(Math.round(500*Math.sin(i*Math.PI*2*440/16000)),44+2*i);
const track = {id:'lx04-fixture',title:'移植测试音轨',artist:'设备测试'};
let streams=0, searches=0;
const server = http.createServer((req,res)=>{
  if(req.socket.remoteAddress !== deviceAddress) {res.writeHead(403).end(); return;}
  const path = new URL(req.url,'http://test.invalid').pathname;
  if(path==='/rest/stream.view'){streams++;res.writeHead(200,{'Content-Type':'audio/wav','Content-Length':bytes.length}).end(bytes);return;}
  const command = path.split('/').at(-1);
  const songData = command==='search3.view' ? {searchResult3:{song:[track]}} : command==='getRandomSongs.view' ? {randomSongs:{song:[track]}} : {};
  if(command==='search3.view'||command==='getRandomSongs.view') searches++;
  res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify({'subsonic-response':{status:'ok',...songData}}));
});
await new Promise((resolve,reject)=>server.listen(0,address,resolve).once('error',reject));
const events = async () => (await (await request('voice/log')).json()).events;
try {
  await request('config/services/music','PUT',{enabled:true,prefer_local:true,library:{endpoint:`http://${address}:${server.address().port}`,user:'fixture',secret:'fixture-only'}});
  await waitFor(async function gateway(){return (await (await request('mode')).json()).devices.some(d=>d.device==='lx04-mate');},12000);
  let chatStatus;
  const chat = request('chat','POST',{text:'请在本地曲库搜索并播放《移植测试音轨》。直接调用点歌工具开始播放，不用播报回答。'}).then(r=>r.text()).then(text=>{
    chatStatus=text.split(/\r?\n/).filter(line=>line.startsWith('data: ')).map(line=>JSON.parse(line.slice(6))).filter(row=>['tool_start','tool_result','error'].includes(row.type)).map(row=>({type:row.type,tool:row.name??row.tool,status:row.status,code:row.code}));
  }).catch(error=>{chatStatus=[{type:'request_error',message:error.message}];});
  const started = await waitFor(async function musicStarts(){return (await events()).find(e=>e.kind==='music_play_start'&&e.device==='lx04-mate');},36000).catch(e=>{console.log(JSON.stringify({searches,streams,chatStatus}));throw e;});
  if (uninterrupted === '1') {
    const finished=await waitFor(async function hardwareFinishes(){return (await events()).find(e=>e.kind==='play_finished'&&e.play_id===started.play_id);},24000);
    assert.equal(finished.played_ms,16000);
    assert.equal(streams,1);
    await chat;
    console.log(JSON.stringify({searches,streams,played_ms:finished.played_ms,progress_basis:finished.progress_basis,chatStatus}));
  } else {
    await new Promise(resolve=>setTimeout(resolve,2300));
    const endpoint = 'devices/lx04-mate/program/';
    const pause = await (await request(endpoint+'pause','POST')).json();
    assert(pause.paused && pause.confirmed);
    const paused=(await events()).find(e=>e.kind==='media_paused');
    assert.equal(paused.play_id,started.play_id); assert(paused.position_ms>0 && paused.position_ms<16000);
    await new Promise(resolve=>setTimeout(resolve,3000));
    assert.equal(streams,1);
    const resume = await (await request(endpoint+'resume','POST')).json();
    assert(resume.resumed && resume.confirmed);
    const restarted=await waitFor(async function musicResumes(){return (await events()).find(e=>e.kind==='music_play_start'&&e.play_id!==started.play_id);},6000);
    assert.equal(restarted.start_ms,paused.position_ms);
    const finished=await waitFor(async function hardwareFinishes(){return (await events()).find(e=>e.kind==='play_finished'&&e.play_id===restarted.play_id);},22000);
    assert.equal(finished.played_ms + restarted.start_ms, 16000);
    assert.equal(finished.progress_basis, 'written');
    assert.equal(streams,2);
    await chat;
    console.log(JSON.stringify({searches,streams,paused_ms:paused.position_ms,resumed_ms:restarted.start_ms,played_ms:finished.played_ms,progress_basis:finished.progress_basis,pause:{target:pause.target,confirmed:pause.confirmed},resume:{target:resume.target,confirmed:resume.confirmed},chatStatus}));
  }
} finally {server.closeAllConnections(); server.close();}
