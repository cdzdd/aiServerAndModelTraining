import { expect, it } from 'vitest'
import { decodeChatEvents } from './stream'

async function* bytes(...parts:Uint8Array[]) {for(const part of parts) yield part}
async function collect(parts:Uint8Array[]) {const events=[];for await(const event of decodeChatEvents(bytes(...parts)))events.push(event);return events}
const encoder=new TextEncoder()
const meta='event: meta\r\ndata: {"user_message_id":"u","assistant_message_id":"a"}\r\n\r\n'
const done='event: done\r\ndata: {"answer_status":"answered","evidence_level":"sufficient","intent":"knowledge"}\r\n\r\n'

it('decodes a Chinese UTF-8 character split across bytes and CRLF event boundaries',async()=>{
  const all=encoder.encode(meta+'event: delta\r\ndata: {"text":"你"}\r\n\r\n'+done)
  const split=all.indexOf(0xe4)+1
  const events=await collect([all.slice(0,split),all.slice(split,split+1),all.slice(split+1,all.length-1),all.slice(all.length-1)])
  expect(events).toEqual([
    {type:'meta',user_message_id:'u',assistant_message_id:'a'},
    {type:'delta',text:'你'},
    {type:'done',answer_status:'answered',evidence_level:'sufficient',intent:'knowledge'},
  ])
})

it('joins multiple data lines and parses citations without evaluating text',async()=>{
  const input=meta+'event: citations\ndata: {\ndata: "items":[{"index":1,"title":"<script>x</script>","quote":"原文"}]\ndata: }\n\n'+done
  const events=await collect([encoder.encode(input)])
  expect(events[1]).toEqual({type:'citations',items:[{index:1,title:'<script>x</script>',quote:'原文'}]})
})

it('accepts a terminal error event without a success done',async()=>{
  const events=await collect([encoder.encode(meta+'event: error\ndata: {"code":"MODEL_FAILED","message":"生成失败"}\n\n')])
  expect(events.at(-1)).toEqual({type:'error',code:'MODEL_FAILED',message:'生成失败'})
})

it('accepts only known progress stages after meta without exposing extra payload fields',async()=>{
  const stages=['preparing','rewriting','retrieving','queued','generating','validating']
  const updates=stages.map(stage=>'event: progress\ndata: '+JSON.stringify({stage})+'\n\n').join('')
  const events=await collect([encoder.encode(meta+updates+done)])
  expect(events.slice(1,-1)).toEqual(stages.map(stage=>({type:'progress',stage})))
  for(const payload of [{stage:'unknown'},{stage:'queued',text:'unvalidated model text'},{stage:42}]) {
    await expect(collect([encoder.encode(meta+'event: progress\ndata: '+JSON.stringify(payload)+'\n\n'+done)])).rejects.toThrow()
  }
  await expect(collect([encoder.encode(updates+done)])).rejects.toThrow()
})

it('accepts bounded desktop trace events and ignores malformed optional telemetry',async()=>{
  const sample={stage:'decoding',elapsed_ms:184,chunks:7,characters:23}
  const trace=(value:unknown)=>'event: compute_trace\ndata: '+JSON.stringify(value)+'\n\n'
  const invalid=[
    {...sample,text:'未经核对的文本'},
    {...sample,stage:'unknown'},
    {...sample,elapsed_ms:120001},
    {...sample,chunks:8193},
    {...sample,chunks:1.25},
    {...sample,characters:-1},
    {...sample,characters:32769},
    {...sample,characters:'23'},
  ]
  const frames=trace(sample)+invalid.map(trace).join('')+'event: compute_trace\ndata: invalid\n\n'
  const events=await collect([encoder.encode(meta+frames+done)])
  expect(events).toHaveLength(3)
  expect(events[1]).toEqual({type:'compute_trace',...sample})
  expect(events[2]?.type).toBe('done')
})

it('rejects missing meta, unknown event, duplicate done, and incomplete EOF',async()=>{
  await expect(collect([encoder.encode('event: delta\ndata: {"text":"x"}\n\n'+done)])).rejects.toThrow()
  await expect(collect([encoder.encode(meta+'event: surprise\ndata: {}\n\n'+done)])).rejects.toThrow()
  await expect(collect([encoder.encode(meta+done+done)])).rejects.toThrow()
  await expect(collect([encoder.encode(meta+'event: delta\ndata: {"text":"x"}\n\n')])).rejects.toThrow()
})
