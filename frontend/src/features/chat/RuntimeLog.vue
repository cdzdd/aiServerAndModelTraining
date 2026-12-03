<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ModelStatus } from './api'
import { progressLabels } from './status'
import type { ComputeTraceStage, RuntimeLogEntry } from './stream'

const props=defineProps<{
  entries:readonly RuntimeLogEntry[];modelStatus:ModelStatus|null;active:boolean;requested:boolean
}>()
const openedOnMount=globalThis.matchMedia?.('(min-width:1160px)').matches ?? true
const viewport=ref<HTMLElement|null>(null)
let followsLatest=true
const hasDesktopTrace=computed(()=>props.entries.some(item=>item.type==='compute_trace'))
const desktopLabels:Record<ComputeTraceStage,string>={
  claimed:'已领取计算任务',
  requesting:'请求 Ollama 推理',
  first_chunk:'收到首个片段',
  decoding:'正在解码',
  completed:'推理完成',
  submitting:'提交计算结果',
}
const hint=computed(()=>{
  if(props.modelStatus?.provider==='queued' && props.modelStatus.state==='offline') return '台式机未连接。'
  if(props.modelStatus && props.modelStatus.provider!=='queued') return '当前未使用台式机推理。'
  if(hasDesktopTrace.value) return ''
  if(props.active) return '等待台式机上报本轮日志。'
  if(props.requested) return '本轮未收到台式机日志。'
  return '发送问题后查看本轮运行日志。'
})

function follow() {
  const target=viewport.value
  if(target && followsLatest) target.scrollTop=target.scrollHeight
}
function noteScroll() {
  const target=viewport.value
  if(target) followsLatest=target.scrollHeight-target.scrollTop-target.clientHeight<18
}
watch(()=>props.entries.at(-1)?.id,()=>{
  if(!props.entries.length) followsLatest=true
  follow()
},{flush:'post'})
</script>

<template>
  <aside class="runtime-log" aria-label="台式机运行日志">
    <details :open="openedOnMount" @toggle="follow">
      <summary>
        <span class="terminal-mark" aria-hidden="true">&gt;_</span>
        <span class="terminal-title">台式机运行日志</span>
        <span v-if="active" class="runtime-state">请求进行中</span>
      </summary>
      <div ref="viewport" class="runtime-viewport" tabindex="0" aria-label="本轮处理记录" @scroll.passive="noteScroll">
        <p v-if="hint" class="runtime-hint">{{ hint }}</p>
        <ol v-if="entries.length" aria-live="off" class="runtime-entries">
          <li v-for="item in entries" :key="item.id" :class="{desktop:item.type==='compute_trace'}">
            <span class="runtime-source">{{ item.type==='compute_trace'?'台式机':'云端' }}</span>
            <div v-if="item.type==='compute_trace'">
              <span>{{ desktopLabels[item.stage] }}</span>
              <div class="runtime-metrics">
                <span>{{ item.elapsed_ms }} ms</span><span v-if="item.chunks">{{ item.chunks }} 片段</span><span v-if="item.characters">{{ item.characters }} 字符</span>
              </div>
            </div>
            <span v-else>{{ progressLabels[item.stage] }}</span>
          </li>
        </ol>
      </div>
    </details>
  </aside>
</template>

<style scoped>
.runtime-log { min-width: 0; color: #eef4f2; background: #202523; border: 1px solid #333b37; border-radius: 14px; overflow: hidden; }
summary { display: flex; gap: 8px; align-items: center; min-height: 48px; padding: 8px 12px; color: inherit; list-style: none; cursor: pointer; }
summary::-webkit-details-marker { display: none; }
summary::after { content: ""; flex: none; width: 6px; height: 6px; margin-left: auto; border: solid #a5b6ae; border-width: 0 1px 1px 0; transform: rotate(-45deg); }
details[open] summary::after { transform: rotate(45deg); }
.terminal-title { font-size: 13px; font-weight: 600; overflow-wrap: anywhere; }
.terminal-mark { display: grid; flex: none; place-items: center; width: 23px; height: 23px; border-radius: 5px; background: #34433b; color: #a5e4c5; font: 700 12px ui-monospace, Consolas, monospace; }
.runtime-state { color: #b2e6ca; font-size: 10px; white-space: nowrap; }
.runtime-viewport { min-height: 124px; max-height: min(52vh, 470px); overflow: auto; overscroll-behavior: contain; border-top: 1px solid #39453e; padding: 7px 11px; scrollbar-color: #61746a #202523; }
.runtime-hint { margin: 5px 0; color: #bfcdc6; font-size: 12px; }
.runtime-entries { list-style: none; margin: 0; padding: 0; }
.runtime-entries li { display: grid; grid-template-columns: 3.3em minmax(0,1fr); gap: 5px; padding: 8px 1px; border-bottom: 1px solid #323e36; line-height: 1.5; font-size: 12px; }
.runtime-entries li:last-child { border: 0; }
.runtime-source { color: #b7c7bf; font-size: 11px; }
.desktop .runtime-source { color: #a4e6c4; }
.runtime-metrics { display: flex; gap: 2px 7px; flex-wrap: wrap; margin-top: 2px; color: #b9cbbf; font: 11px ui-monospace, Consolas, monospace; }
.runtime-metrics > span { white-space: nowrap; }
</style>
