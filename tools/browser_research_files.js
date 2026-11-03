async page => {
  const button = name => page.getByRole('button', {name, exact:true});
  const openTool = async name => {
    const group = page.getByRole('navigation', {name:'创作工具'}).locator('details')
      .filter({has:page.getByRole('button', {name, exact:true, includeHidden:true})});
    if (!await group.evaluate(el => el.open)) await group.locator('summary').click();
    await button(name).click();
  };
  await page.setViewportSize({width:1440,height:900});
  if (await button('返回书库').count()) await button('返回书库').click();
  await button('打开创作室').click();
  await page.getByRole('button', {name:/归帆 · 工作台验收/}).last().click();
  await openTool('导入与拆书');
  await page.getByText('导入 TXT、EPUB 或作品交接包', {exact:true}).click();
  const title = '合成导入验收' + Date.now();
  const original = '第一章 灯塔\n雨停以后，她拆开了信。\n第二章 归途\n信的背面写着回家的路。';
  await page.getByLabel('文件（最多 16 MiB）', {exact:true}).setInputFiles({name:title+'.txt',mimeType:'text/plain',buffer:Buffer.from(original)});
  await page.getByLabel('书名',{exact:true}).fill(title);
  if (!await button('返回书库').isDisabled()) throw new Error('Unimported file did not protect navigation');
  if (await page.getByLabel('允许后续模型分析发送至远端服务',{exact:true}).isChecked()) throw new Error('Remote processing unexpectedly enabled');
  await button('预览章节与覆盖范围').click();
  await page.getByText(/文件内 2 章，原作总章数 未知/).waitFor();
  await page.getByLabel('已核对分章、作品身份与处理范围，保存此原件副本',{exact:true}).check();
  await page.getByLabel('书名',{exact:true}).fill(title+'修订');
  if (await button('确认导入研究库').count()) throw new Error('Changed title retained stale preview approval');
  await button('预览章节与覆盖范围').click();
  await page.getByLabel('已核对分章、作品身份与处理范围，保存此原件副本',{exact:true}).check();
  await button('确认导入研究库').click();
  await page.getByText('固定资料已保存，尚未调用模型。',{exact:true}).waitFor();
  const savedCard = page.locator('.studio-card').filter({has:page.getByRole('button',{name:new RegExp(title+'修订.*查看原件副本')})});
  await savedCard.getByText(/已存 2 章；来源缺章数未知/).waitFor();
  await page.getByRole('combobox',{name:'资料章节',exact:true}).selectOption({index:1});
  await button('读取原件副本正文').click();
  const content = await page.getByRole('textbox',{name:'资料原文',exact:true}).inputValue();
  if (!content.includes('雨停以后，她拆开了信。')) throw new Error('Imported Chinese source differs');
  await openTool('写正文');
  await openTool('导入与拆书');
  await page.getByRole('button',{name:new RegExp(title+'修订.*查看原件副本')}).click();
  await page.getByRole('combobox',{name:'资料章节',exact:true}).selectOption({index:1});
  await button('读取原件副本正文').click();
  if (await page.getByRole('textbox',{name:'资料原文',exact:true}).inputValue() !== content) throw new Error('Reopened research content differs');
  await page.screenshot({path:'output/playwright/p7-research-import.png'});
  return {passed:['Chinese TXT chapters','unknown total preserved','no implicit remote authorization','preview invalidated by edit','saved source readback','tool switch and reopen'],real_model_used:false};
}
