async (page) => {
  // Run in the isolated browser fixture, already paired and inside the studio.
  const button = name => page.getByRole('button', {name, exact:true});
  const checks = [];
  if (await button('建立作品资料库').count()) await button('建立作品资料库').click();
  await page.getByLabel('新作品书名').fill('报告验收 ' + Date.now());
  await button('建立作品').click();
  await button('文章精修').click();
  await page.getByText('粘贴并保留原稿', {exact:true}).click();
  await page.getByLabel('文章标题', {exact:true}).fill('检测用原文');
  await page.getByLabel('文章原稿', {exact:true}).fill('内容😀。\n原稿保持完整。');
  await button('保存原稿并打开').click();
  await button('检测报告').click();
  const panel = page.getByRole('region', {name:'检测报告管理'});
  await page.getByLabel('绑定稿件版本').selectOption({index:1});
  await page.getByText('当前正式版本', {exact:true}).waitFor();
  await page.getByLabel('报告原件', {exact:true}).setInputFiles('D:/AIProjects/InkRealm/.cache/browser-report.json');
  await page.getByText('已读取：browser-report.json', {exact:true}).waitFor();
  if (!await button('正文').isDisabled()) throw new Error('unsaved import navigation guard missing');
  await page.getByLabel('核对指标与文本绑定（关闭时仅归档）').check();
  await button('使用所选原文作为提交文本（请核对）').click();
  await page.getByLabel('检测服务名称').fill('合成报告');
  await page.getByLabel('服务端点或网页地址').fill('fixture://offline');
  await page.getByLabel('我已核对指标含义与单位').check();
  await button('预览报告导入').click();
  await panel.getByText('已绑定所选版本 · 该版本目标满足', {exact:true}).waitFor();
  if (!await button('确认保存报告').isDisabled()) throw new Error('confirmation gate missing');
  await page.getByLabel('说明', {exact:true}).fill('浏览器合成验收，不是真实服务报告');
  if (await button('确认保存报告').count()) throw new Error('edited preview was still saveable');
  checks.push('source selection, Unicode binding, exact zero and invalidated confirmation');
  await button('预览报告导入').click();
  await page.getByLabel('我已核对预览，保存为证据记录').check();
  let lost = true; const packets = [];
  await page.route('**/detection/reports', async route => {
    if (route.request().method() !== 'POST') return route.continue();
    packets.push(route.request().postDataJSON());
    if (lost) { lost = false; await route.fetch(); await route.abort('failed'); }
    else await route.continue();
  });
  await button('确认保存报告').click();
  await panel.getByRole('alert').waitFor();
  await button('确认保存报告').click();
  await panel.getByRole('status').filter({hasText:'报告原件及预览已保存'}).waitFor();
  if (packets.length !== 2 || JSON.stringify(packets[0]) !== JSON.stringify(packets[1])) throw new Error('lost ACK retry packet changed');
  await page.unroute('**/detection/reports');
  await panel.getByRole('heading', {name:'browser-report.json',exact:true}).waitFor();
  if (await panel.locator('article').count() !== 1) throw new Error('duplicate report archived');
  checks.push('lost ACK retry returns one immutable archive');
  const downloadEvent = page.waitForEvent('download');
  await button('导出报告原件').click();
  const download = await downloadEvent;
  await download.saveAs('D:/AIProjects/InkRealm/output/playwright/detection-original.json');
  checks.push('original download saved for independent byte comparison');
  await button('结束本次导入').click();
  await button('正文').click();
  await button('检测报告').click();
  await panel.getByRole('heading', {name:'browser-report.json',exact:true}).waitFor();
  await panel.getByText('查看归属与保存时的判定',{exact:true}).click();
  for (const width of [1440,1024,720]) {
    await page.setViewportSize({width,height:1000});
    if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)) throw new Error('horizontal overflow at '+width);
    if (width !== 1024) await page.screenshot({path:`output/playwright/detection-${width}.png`,fullPage:true});
  }
  checks.push('archive readback, source details and responsive layout');
  await page.getByLabel('报告原件',{exact:true}).setInputFiles('D:/AIProjects/InkRealm/.cache/raw.pdf');
  await page.getByText('已读取：raw.pdf',{exact:true}).waitFor();
  await button('预览报告导入').click();
  await panel.getByText('尚未绑定 · 未判定',{exact:true}).waitFor();
  await page.getByLabel('我已核对预览，保存为证据记录').check();
  await button('确认保存报告').click();
  await panel.getByRole('heading',{name:'raw.pdf',exact:true}).waitFor();
  if (await panel.locator('article').count() !== 2) throw new Error('raw-only archive missing');
  await button('结束本次导入').click();
  checks.push('unbound PDF preserves original without inventing a result');
  return {passed:checks, real_detection_used:false, native_desktop_checked:false};
}
