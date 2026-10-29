async (page) => {
  // Continue after browser_detection.js, using the same isolated project.
  const button = name => page.getByRole('button', {name, exact:true});
  const result = page.getByRole('region', {name:'报告比较结果'});
  await page.getByLabel(/选择比较：browser-report.json/).check();
  await button('比较所选报告（1）').click();
  await result.getByText('AI 指标：所选报告均满足目标',{exact:true}).waitFor();
  await result.getByText('疑似 指标：证据不足，无法判断',{exact:true}).waitFor();
  await page.getByLabel('比较哪些指标').selectOption('ai');
  if (await result.count()) throw new Error('changed comparison configuration retained old result');
  await button('比较所选报告（1）').click();
  await result.getByText('AI 指标：所选报告均满足目标',{exact:true}).waitFor();
  await page.getByLabel(/选择比较：raw.pdf/).check();
  await button('比较所选报告（2）').click();
  await result.getByText('选择了 2 份记录；未绑定 1 份。',{exact:true}).waitFor();
  await page.getByLabel('报告原件',{exact:true}).setInputFiles('D:/AIProjects/InkRealm/.cache/suspected.json');
  await page.getByText('已读取：suspected.json',{exact:true}).waitFor();
  await page.getByLabel('绑定稿件版本').selectOption({index:1});
  await page.getByText('当前正式版本',{exact:true}).waitFor();
  await page.getByLabel('核对指标与文本绑定（关闭时仅归档）').check();
  await button('使用所选原文作为提交文本（请核对）').click();
  await page.getByLabel('检测服务名称').fill('合成报告');
  await page.getByLabel('服务端点或网页地址').fill('fixture://offline');
  await page.getByLabel('指标类别').selectOption('suspected');
  await page.getByLabel('报告字段路径（层级用 / 分隔）').fill('suspected');
  await page.getByLabel('我已核对指标含义与单位').check();
  await button('预览报告导入').click();
  await page.getByText('已绑定所选版本 · 该版本目标未满足',{exact:true}).waitFor();
  await page.getByLabel('我已核对预览，保存为证据记录').check();
  await button('确认保存报告').click();
  await page.getByRole('heading',{name:'suspected.json',exact:true}).waitFor();
  await button('结束本次导入').click();
  await page.getByLabel(/选择比较：raw.pdf/).uncheck();
  await page.getByLabel(/选择比较：suspected.json/).check();
  await page.getByLabel('比较哪些指标').selectOption('both');
  await button('比较所选报告（2）').click();
  await result.getByText('疑似 指标：存在未满足目标的报告',{exact:true}).waitFor();
  await result.getByText('AI 指标：所选报告均满足目标',{exact:true}).waitFor();
  for (const width of [1440,720]) {
    await page.setViewportSize({width,height:1000});
    if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)) throw new Error('comparison overflow at '+width);
    await page.screenshot({path:`output/playwright/detection-comparison-${width}.png`,fullPage:true});
  }
  return {passed:['missing metric stays indeterminate','configuration change invalidates comparison','unlinked originals remain separate','AI zero does not conceal suspected nonzero','responsive comparison view'], real_detection_used:false};
}
