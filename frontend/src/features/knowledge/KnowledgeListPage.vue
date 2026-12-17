<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElButton } from 'element-plus'
import { session } from '../auth/session'
import { errorMessage } from '../../shared/api/errors'
import { createKnowledge, listKnowledge, searchKnowledge, updateKnowledge, type KnowledgeBase, type KnowledgeInput, type KnowledgeSearchHit } from './api'
const admin=computed(()=>session.state.user?.role==='admin')
const items=ref<KnowledgeBase[]>([]),page=ref(1),total=ref(0),loading=ref(false),saving=ref(false),error=ref(''),message=ref('')
const editing=ref(false),selected=ref<KnowledgeBase|null>(null)
const form=ref<KnowledgeInput>({name:'',description:'',visibility:'restricted'})
async function load(target=page.value) {
  if(loading.value) return
  loading.value=true;error.value='';items.value=[]
  try {const result=await listKnowledge(target);items.value=result.items;page.value=result.page;total.value=result.total}
  catch(cause) {error.value=errorMessage(cause)}
  finally {loading.value=false}
}
function edit(kb:KnowledgeBase|null) {
  selected.value=kb;editing.value=true;error.value='';message.value=''
  form.value=kb?{name:kb.name,description:kb.description,visibility:kb.visibility}:{name:'',description:'',visibility:'restricted'}
}
async function save() {
  if(saving.value) return
  if(!form.value.name.trim()) {error.value='知识库名称不能为空。';return}
  saving.value=true;error.value=''
  try {
    if(selected.value) await updateKnowledge(selected.value,form.value)
    else await createKnowledge(form.value)
    editing.value=false;message.value='知识库已保存。';await load(1)
  } catch(cause) {error.value=errorMessage(cause)}
  finally {saving.value=false}
}
async function toggle(kb:KnowledgeBase) {
  if(saving.value) return
  saving.value=true;error.value=''
  try {await updateKnowledge(kb,{is_active:!kb.is_active});await load()}
  catch(cause) {error.value=errorMessage(cause)}
  finally {saving.value=false}
}
const draft=ref(''), query=ref(''), searchError=ref(''), searchLoading=ref(false)
const hits=ref<KnowledgeSearchHit[]>([]), searchPage=ref(1), searchTotal=ref(0), searchSize=ref(20)
const kinds={knowledge_base:'知识库',faq:'常见问题',document:'文档'}
let searchVersion=0

async function runSearch(value=draft.value.trim(), target=1) {
  if (!value || saving.value) return
  const current=++searchVersion
  query.value=value;editing.value=false;searchError.value='';searchLoading.value=true;hits.value=[]
  try {
    const result=await searchKnowledge(value,target)
    if (current!==searchVersion) return
    hits.value=result.items;searchPage.value=result.page;searchTotal.value=result.total;searchSize.value=result.page_size
  } catch(cause) {
    if (current===searchVersion) searchError.value=errorMessage(cause)
  } finally {
    if (current===searchVersion) searchLoading.value=false
  }
}
function clearSearch() {
  searchVersion++
  query.value='';draft.value='';hits.value=[];searchLoading.value=false;searchError.value=''
}
watch(draft,value=>{if(!value.trim() && query.value) clearSearch()})
onMounted(()=>load())
</script>
<template>
  <header class="page-heading knowledge-heading">
    <div><p class="eyebrow">知识与服务</p><h1>知识库</h1><p class="muted">查看获授权的知识与常见问题。{{ admin?'管理员可维护内容和成员。':'' }}</p></div>
    <form class="knowledge-search" role="search" aria-label="知识内容搜索" @submit.prevent="runSearch()">
      <label class="sr-only" for="knowledge-query">搜索知识库内容</label>
      <input id="knowledge-query" v-model="draft" type="search" maxlength="80" placeholder="搜索知识库、FAQ 或文档">
      <ElButton type="primary" native-type="submit" :disabled="saving || !draft.trim() || (searchLoading && draft.trim()===query)">搜索</ElButton>
      <ElButton v-if="query" aria-label="清空搜索" @click="clearSearch">清空</ElButton>
    </form>
  </header>
  <p v-if="error" role="alert" class="error">{{ error }}</p>
  <p v-if="message" role="status" class="success">{{ message }}</p>
  <section v-if="query" class="panel search-results" aria-label="知识搜索结果" :aria-busy="searchLoading">
    <p v-if="searchLoading" role="status">正在查找知识内容…</p>
    <p v-else-if="searchError" role="alert" class="error">{{ searchError }}</p>
    <p v-else-if="!hits.length" role="status">没有找到包含这些关键词的内容。</p>
    <template v-else>
      <p class="muted" role="status">找到 {{ searchTotal }} 条结果</p>
      <ol class="result-list">
        <li v-for="hit in hits" :key="hit.kind+hit.id">
          <div class="result-heading"><RouterLink :to="'/knowledge/'+hit.kb_id">{{ hit.title }}</RouterLink><span class="status-tag">{{ kinds[hit.kind] }}</span></div>
          <small v-if="hit.kind!=='knowledge_base'">{{ hit.kb_name }}</small>
          <p v-if="hit.snippet" class="result-snippet">{{ hit.snippet }}</p>
        </li>
      </ol>
    </template>
    <nav v-if="!searchLoading && !searchError && searchTotal>searchSize" class="pagination" aria-label="搜索结果分页">
      <ElButton :disabled="searchPage===1" @click="runSearch(query,searchPage-1)">上一页</ElButton>
      <span>第 {{ searchPage }} 页</span>
      <ElButton :disabled="searchPage*searchSize>=searchTotal" @click="runSearch(query,searchPage+1)">下一页</ElButton>
    </nav>
  </section>
  <section v-else class="panel">
    <div class="actions"><ElButton v-if="admin" type="primary" :disabled="saving || loading" @click="edit(null)">新建知识库</ElButton><ElButton :disabled="saving || loading" @click="editing=false;load()">刷新列表</ElButton></div>
    <p v-if="loading" role="status">正在加载知识库…</p>
    <p v-else-if="!items.length && !error">暂无可访问的知识库。</p>
    <div v-else-if="items.length" class="table-scroll">
      <table><caption class="sr-only">知识库列表</caption><thead><tr><th>知识库</th><th>访问范围</th><th>状态</th><th v-if="admin">操作</th></tr></thead>
        <tbody><tr v-for="kb in items" :key="kb.id">
          <td><RouterLink v-if="kb.is_active" :to="'/knowledge/'+kb.id">{{ kb.name }}</RouterLink><strong v-else>{{ kb.name }}</strong><small>{{ kb.description }}</small></td>
          <td>{{ kb.visibility==='public'?'所有登录用户':'仅授权成员' }}</td><td><span class="status-tag" :class="{ active: kb.is_active }">{{ kb.is_active?'已启用':'已停用' }}</span></td>
          <td v-if="admin"><div class="row-actions"><ElButton :disabled="saving || editing" @click="edit(kb)">编辑知识库</ElButton><ElButton :disabled="saving || editing" @click="toggle(kb)">{{ kb.is_active?'停用知识库':'启用知识库' }}</ElButton></div></td>
        </tr></tbody>
      </table>
    </div>
    <nav v-if="total>20" class="pagination" aria-label="知识库分页"><ElButton :disabled="loading || saving || page===1" @click="editing=false;load(page-1)">上一页</ElButton><span>第 {{ page }} 页 · 共 {{ total }} 个</span><ElButton :disabled="loading || saving || page*20>=total" @click="editing=false;load(page+1)">下一页</ElButton></nav>
  </section>
  <section v-if="admin && editing" class="panel editor">
    <h2>{{ selected?'编辑知识库':'新建知识库' }}</h2>
    <form @submit.prevent="save"><fieldset :disabled="saving">
      <label for="kb-name">知识库名称</label><input id="kb-name" v-model="form.name" required maxlength="100">
      <label for="kb-description">知识库说明</label><textarea id="kb-description" v-model="form.description" rows="3" maxlength="2000" />
      <label for="kb-visibility">访问范围</label><select id="kb-visibility" v-model="form.visibility"><option value="restricted">仅授权成员</option><option value="public">所有登录用户</option></select>
      <p class="muted">“所有登录用户”包含普通用户与客服，匿名访问仍被拒绝。停用后所有角色均无法读取内容。</p>
      <div class="actions"><ElButton type="primary" native-type="submit" :disabled="saving">{{ selected?'保存知识库':'创建知识库' }}</ElButton><ElButton :disabled="saving" @click="editing=false">取消</ElButton></div>
    </fieldset></form>
  </section>
</template>
<style scoped>
textarea{width:100%;padding:10px;border:1px solid var(--edge);border-radius:7px;font:inherit;resize:vertical}
td{max-width:320px;overflow-wrap:anywhere}.row-actions{display:flex;flex-wrap:wrap;gap:8px}.row-actions .el-button{margin:0}
.actions{margin-top:0;margin-bottom:18px}
.knowledge-heading{display:flex;justify-content:space-between;align-items:flex-end;flex-wrap:wrap;gap:12px 20px}
.knowledge-search{display:flex;align-items:center;gap:8px;flex:0 1 440px;min-width:0;margin:0}
.knowledge-search input{flex:1;min-width:0}
.knowledge-search .el-button{margin:0}
.result-list{list-style:none;margin:0;padding:0}
.result-list li{padding:12px 0;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
.result-list li:last-child{border-bottom:0}
.result-heading{display:flex;align-items:baseline;flex-wrap:wrap;gap:6px 10px}
.result-heading a{font-weight:550}
.result-snippet{margin:6px 0 0}
@media(max-width:680px){table,tbody,tr,td{display:block}thead{display:none}tr{padding:14px 0;border-bottom:1px solid var(--line)}td{border:0;max-width:none;padding:6px 8px}td:first-child{font-weight:600}.row-actions{margin-top:6px}}
@media(max-width:680px) {
  .knowledge-heading {align-items:stretch;flex-direction:column}
  .knowledge-search {width:100%;min-width:0;flex:auto;gap:6px}
  .knowledge-search .el-button {padding-inline:10px}
  tr {display:grid;grid-template-columns:minmax(0,1fr) auto;gap:6px;align-items:center}
  td {padding:2px 0;font-size:13px}
  td:first-child,td:nth-child(4) {grid-column:1/-1}
  td:first-child {font-size:15px;font-weight:500}
  td small {font-weight:400}
  td a {display:inline-block;padding-block:4px}
}
</style>
