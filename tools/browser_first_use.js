async page => {
  await page.reload();
  const b = name => page.getByRole('button', {name, exact:true});
  await b('开发配对').click();
  await page.getByLabel('回环地址').fill('http://127.0.0.1:53631');
  await page.getByLabel('临时会话').fill('fixture-author-browser');
  await b('连接').click();
  await Promise.race([page.getByLabel('资料库密码',{exact:true}).waitFor(), page.locator('.application-bar').waitFor()]);
  if (await page.getByLabel('资料库密码',{exact:true}).isVisible()) {
    await page.getByLabel('资料库密码',{exact:true}).fill('fixture-only-author-browser-password');
    await b('解锁书房').click();
  }
  await page.setViewportSize({width:1440,height:1000});
  await b('去写正文').click();
  await page.getByRole('heading',{name:'选一本书，开始写正文。'}).waitFor();
  await b('潮汐来信 · 作者工具验收').click();
  await page.getByRole('heading',{name:'选择要写的章节'}).waitFor();
  if (await page.getByRole('heading',{name:'从这一步开始'}).count()) throw Error('write intent lost after project selection');
  await page.getByRole('button',{name:/01.*第 1 章 潮声/}).click();
  await b('开始写／修改这一章').waitFor();
  await b('返回书库').click();
  await b('开始写小说').click();
  await page.getByRole('heading',{name:'给新故事一个暂用书名。'}).waitFor();
  await page.getByLabel('新作品书名',{exact:true}).fill('首次使用回归作品');
  await b('建立作品').click();
  await page.waitForFunction(()=>document.querySelector('.tool-location strong')?.textContent==='设计剧情');
  const tool = async name => { await b('全部创作工具').click(); await page.getByLabel('搜索创作工具').fill(name); await page.locator('.tool-results').getByRole('button',{name,exact:true}).click(); };
  await tool('今天做什么');
  if (!await page.locator('.creator-goals button[data-primary="true"]').innerText().then(s=>s.includes('构思这本书'))) throw Error('empty project recommends continue');
  await page.screenshot({path:'output/playwright/first-use-empty-project.png'});
  await page.getByRole('button',{name:/^直接写第一章 /}).click();
  await b('建立第一章').click();
  await b('开始写／修改这一章').click();
  await page.getByLabel('章节正文').fill('她推开门，看见桌上那封没有署名的信。');
  await b('保存草稿').click();
  await page.waitForFunction(()=>!Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()==='返回书库')?.disabled);
  await page.screenshot({path:'output/playwright/first-use-first-chapter.png'});
  await tool('今天做什么');
  if (!await page.locator('.creator-goals button[data-primary="true"]').innerText().then(s=>s.includes('我要继续写'))) throw Error('project recommendation did not update after chapter creation');
  await page.getByRole('button',{name:/^我要继续写 /}).click();
  await b('开始写／修改这一章').waitFor();
  if (await page.getByRole('heading',{name:'创作导图',exact:true}).count()) throw Error('continue incorrectly requires an outline');
  await page.setViewportSize({width:720,height:900});
  if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1)) throw Error('writing flow overflows');
  return {write_intent:true,new_book_starts_with_story:true,state_based_primary:true,first_chapter_saved_without_outline_or_ai:true,continue_without_outline:true};
}
