import { afterEach, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import KnowledgeListPage from './KnowledgeListPage.vue'

enableAutoUnmount(afterEach)
afterEach(()=>vi.unstubAllGlobals())

const base={id:'base-1',name:'会议支持',description:'设备指南',visibility:'public',is_active:true,version:1}
const faq={id:'faq-1',kb_id:base.id,kb_name:base.name,kind:'faq',title:'投屏故障',snippet:'核对 HDMI 接口。'}
const page=(items:unknown[])=>new Response(JSON.stringify({items,total:items.length,page:1,page_size:20}))
function mountPage() {
  return mount(KnowledgeListPage,{global:{stubs:{RouterLink:{
    props:['to'],template:'<a :href="to"><slot /></a>',
  }}}})
}

it('submits a content search and restores the library list on clear',async()=>{
  const urls:string[]=[]
  vi.stubGlobal('fetch',async(url:string)=>{
    urls.push(url)
    return url.includes('/knowledge-search?')?page([faq]):page([base])
  })
  const wrapper=mountPage()
  await flushPromises()
  expect(wrapper.get('table').text()).toContain(base.name)
  await wrapper.get('input[type="search"]').setValue('接口 HDMI')
  await wrapper.get('form[role="search"]').trigger('submit')
  await flushPromises()
  expect(new URL(urls.at(-1)!, 'http://test').searchParams.get('q')).toBe('接口 HDMI')
  const hit=wrapper.get('a[href="/knowledge/base-1"]')
  expect(hit.text()).toBe(faq.title)
  expect(wrapper.text()).toContain(faq.snippet)
  expect(wrapper.find('table').exists()).toBe(false)
  await wrapper.get('button[aria-label="清空搜索"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('table').text()).toContain(base.name)
  expect(wrapper.text()).not.toContain(faq.title)
})

it('ignores a stale search response after the query is cleared',async()=>{
  let resolveSearch!: (response:Response)=>void
  vi.stubGlobal('fetch',async(url:string)=>url.includes('/knowledge-search?')
    ?new Promise<Response>(resolve=>{resolveSearch=resolve}):page([base]))
  const wrapper=mountPage()
  await flushPromises()
  await wrapper.get('input[type="search"]').setValue('投屏')
  await wrapper.get('form[role="search"]').trigger('submit')
  await wrapper.get('button[aria-label="清空搜索"]').trigger('click')
  await flushPromises()
  resolveSearch(page([faq]))
  await flushPromises()
  expect(wrapper.get('table').text()).toContain(base.name)
  expect(wrapper.text()).not.toContain(faq.title)
})
