// Open 导入与拆书 in the synthetic author-tools fixture first.
// Input directory contains only the synthetic 自动学习合成样例.txt.
async page => {
  const b=name=>page.getByRole('button',{name,exact:true});
  await page.getByText('指定文件夹，自动拆书与学习',{exact:true}).click();
  await page.getByLabel('小说文件夹',{exact:true}).fill('D:/AIProjects/InkRealm/.cache/folder-learning-browser-input');
  await page.getByLabel('我有权将此文件夹的小说用于研究',{exact:true}).check();
  await page.getByLabel('保存后自动检查新增或更新的小说',{exact:true}).check();
  if(await page.getByLabel('允许发送必要选段给模型，自动拆书并提炼知识',{exact:true}).isChecked())throw Error('remote learning defaulted on');
  if(!await b('返回书库').isDisabled())throw Error('unsaved folder configuration lost navigation protection');
  await page.getByLabel('确认目录和使用范围；启用自动分析时，同意在上述额度内后台调用模型',{exact:true}).check();
  await b('保存学习设置').click();
  await page.getByText('学习设置已保存。文件稳定后会自动处理；尚未确认的知识会标为候选。',{exact:true}).waitFor();
  await b('立即检查并处理一步').click();
  // Deliberately exercise the scanner's two-second stable-file requirement.
  await page.waitForTimeout(2200);
  await b('立即检查并处理一步').click();
  await page.getByText('自动学习合成样例 · 已完成本地整理',{exact:true}).waitFor();
  await b('立即检查并处理一步').click();
  if(await page.getByText('自动学习合成样例 · 已完成本地整理',{exact:true}).count()!==1)throw Error('duplicate learning job');
  await page.getByText('本轮已登记 0 次调用。',{exact:true}).waitFor();
  await b('暂停文件夹学习').click();
  await b('继续文件夹学习').waitFor();
  const tool=async name=>{await b('全部创作工具').click();await page.getByLabel('搜索创作工具').fill(name);await page.locator('.tool-results').getByRole('button',{name,exact:true}).click();};
  await tool('今天做什么');await tool('导入与拆书');
  await page.getByText('指定文件夹，自动拆书与学习',{exact:true}).click();
  await b('继续文件夹学习').waitFor();
  if(!(await page.getByLabel('小说文件夹',{exact:true}).inputValue()).includes('folder-learning-browser-input'))throw Error('folder setting not persisted');
  await page.getByLabel('允许发送必要选段给模型，自动拆书并提炼知识',{exact:true}).check();
  await page.getByText('请先在“AI 设置”连接模型；也可以暂时只启用本地整理。',{exact:true}).waitFor();
  if(!await b('保存学习设置').isDisabled())throw Error('model-less automation save enabled');
  await b('放弃本次设置修改').click();
  await page.getByLabel('小说文件夹',{exact:true}).scrollIntoViewIfNeeded();
  await page.screenshot({path:'output/playwright/folder-learning-settings.png'});
  await page.setViewportSize({width:720,height:900});
  if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw Error('folder learning overflows');
  await page.screenshot({path:'output/playwright/folder-learning-narrow.png'});
  return {configured_folder:true,local_import:true,deduplicated:true,no_implicit_remote:true,pause_persisted:true,missing_model_guard:true,narrow_layout:true};
}
