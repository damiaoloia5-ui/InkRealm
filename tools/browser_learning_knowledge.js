// Use folder_learning_browser_fixture.py; open its learning panel and refresh knowledge.
async page => {
  await page.getByRole('combobox',{name:/^知识方向/}).selectOption('map');
  await page.waitForFunction(()=>Array.from(document.querySelectorAll('summary')).filter(e=>e.textContent.startsWith('地图设计 ·')).length===3 && !Array.from(document.querySelectorAll('summary')).some(e=>e.textContent.startsWith('副本设计 ·')));
  if(await page.getByText('副本设计 · 以通行规则连接目标与代价',{exact:true}).count())throw Error('knowledge category filter leaked');
  const summary=page.getByText('地图设计 · 让地图路线服务角色目标',{exact:true}).first();
  await summary.click();
  const card=summary.locator('..');
  await card.getByText(/适用：合成样例/).waitFor();
  if(!(await card.locator('blockquote').innerText()).includes('山门'))throw Error('source evidence missing');
  if(!await card.getByRole('button',{name:'收录这条写法',exact:true}).isDisabled())throw Error('candidate auto-approved');
  await card.getByLabel('已回读引文、适用条件和反例',{exact:true}).check();
  await card.getByRole('button',{name:'收录这条写法',exact:true}).click();
  await page.getByText('这条写法已收入案例库，可在创作时选择参考。',{exact:true}).waitFor();
  await page.getByRole('heading',{name:'积累的写作知识',exact:true}).scrollIntoViewIfNeeded();
  await page.screenshot({path:'output/playwright/folder-learning-knowledge.png'});
  await page.getByText('指定文件夹，自动拆书与学习',{exact:true}).click();
  await page.getByText('研究选段与案例库',{exact:true}).click();
  // The existing case library is the same consumer used by the story-writing tools.
  await page.getByText(/^[a-f0-9]{8} · 可用 · 1 条案例$/).first().click();
  await page.getByText('方法：让地图路线服务角色目标',{exact:true}).waitFor();
  await page.setViewportSize({width:720,height:900});
  if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw Error('knowledge view overflow');
  return {categories:true,exact_evidence_visible:true,candidate_not_auto_approved:true,adopted_into_existing_case_library:true,real_provider:false};
}
