import { expect, test } from '@playwright/test'

test('phone: choose a library and switch conversations without a permanent history pane', async ({ page }) => {
  const user = { id:'owner', username:'reader', display_name:'知识服务读者', role:'user', is_active:true }
  const book = { id:'kb', name:'北京工业大学图书馆｜借阅、证件与空间管理', is_active:true, visibility:'public' }
  const conversations = Array.from({length:25}, (_, i) => ({
    id:String(i), user_id:user.id, title:'第'+i+'次研讨室预约和未签到处理流程', mode:'bot',
    kb_ids:[book.id], assigned_agent_id:null, created_at:'2026-12-17', updated_at:'2026-12-17',
  }))
  const list = (items:unknown[]) => ({items,total:items.length,page:1,page_size:50})
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname
    const views:Record<string,unknown> = {
      '/api/v1/auth/me':user,
      '/api/v1/auth/csrf':{csrf_token:'fixture'},
      '/api/v1/model/status':{provider:'queued',model_id:'qwen3',available:true,state:'ready'},
      '/api/v1/knowledge-bases':list([book]),
      '/api/v1/conversations':list(conversations),
    }
    const match = path.match(/\/conversations\/(\d+)(\/messages)?$/)
    const json = match ? (match[2] ? list([]) : conversations[Number(match[1])]) : views[path]
    if (!json) throw new Error('Unexpected route '+path)
    await route.fulfill({ json })
  })
  await page.setViewportSize({width:320,height:640})
  await page.goto('/chat/0')
  await expect(page.getByRole('heading',{name:conversations[0].title})).toBeVisible()
  await expect(page.getByRole('button',{name:'打开会话'}).first()).not.toBeVisible()
  await expect(page.getByRole('button',{name:'发送问题'})).toBeInViewport()
  const history=page.getByRole('button',{name:'会话列表'})
  await history.click()
  await page.getByRole('button',{name:'打开会话'}).nth(1).click()
  await expect(page.getByRole('heading',{name:conversations[1].title})).toBeVisible()
  await expect(history).toHaveAttribute('aria-expanded','false')
  await page.getByRole('button',{name:'新建会话'}).click()
  await expect(page.getByLabel(book.name)).toBeInViewport()
  await page.getByLabel(book.name).check()
  await expect(page.getByLabel(book.name)).toBeChecked()
  await page.getByRole('button',{name:'取消',exact:true}).click()
  for (const width of [320,390,430,768,1280]) {
    await page.setViewportSize({width,height:760})
    expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    if (width>=1024) await expect(page.getByRole('button',{name:'打开会话'}).first()).toBeVisible()
  }
})
