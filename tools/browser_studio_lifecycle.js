async (page) => {
  const button = name => page.getByRole('button', { name, exact: true });
  const tools = [
    ['AI 帮我写', '让这一场发生'],
    ['设计剧情', '设计一段剧情'],
    ['书名与简介', '书名与简介'],
    ['人物与世界', '世界与人物资料'],
    ['故事记忆', '故事仍记得什么'],
    ['地图与日期', '地图、路线与日期'],
    ['导入与拆书', '作品资料'],
    ['导入导出设定', '世界资料导入与导出'],
    ['润色文章', '把已有文字，修得更像你'],
    ['批量润色', '多章与长文精修'],
    ['检测报告', '检测报告'],
    ['我的写作习惯', '留下你的写法'],
    ['写作要求', '写作规则'],
    ['比较修改效果', '原稿与候选对照'],
    ['长篇效果测试', '长篇效果测试'],
    ['备份与恢复', '整库备份与恢复'],
  ];
  const openTool = async name => {
    const group = page.getByRole('navigation', { name: '创作工具' }).locator('details')
      .filter({ has: page.getByRole('button', { name, exact: true, includeHidden: true }) });
    if (!await group.evaluate(el => el.open)) await group.locator('summary').click();
    await button(name).click();
    await page.getByText('正在打开工具…', { exact: true }).waitFor({ state: 'hidden' });
  };
  const errors = [];
  const onError = error => errors.push(error.message);
  page.on('pageerror', onError);
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Performance.enable');
  const heap = async () => {
    // Controlled collection measures retained objects, not normal process RAM.
    await cdp.send('HeapProfiler.collectGarbage');
    const metrics = (await cdp.send('Performance.getMetrics')).metrics;
    return Object.fromEntries(metrics.filter(m => ['JSHeapUsedSize', 'Nodes', 'Documents'].includes(m.name)).map(m => [m.name, m.value]));
  };
  const samples = [];
  try {
    await page.setViewportSize({ width: 1440, height: 900 });
    for (let cycle = 0; cycle < 6; cycle++) {
      for (const [name, heading] of tools) {
        await openTool(name);
        await page.getByRole('heading', { name: heading, exact: true }).waitFor();
        if (await page.getByRole('alert').count()) throw new Error(`Unexpected alert on ${name}`);
      }
      samples.push({ cycle: cycle + 1, ...await heap() });
    }
    await openTool('写正文');
    const text = await page.getByRole('textbox', { name: '章节正文', exact: true }).inputValue();
    if (!text.includes('丢失回执的那句话不能丢')) throw new Error('Tool cycling lost manuscript');
    await button('导出所选文本').click();
    await page.getByRole('status').filter({ hasText: '资料柜' }).waitFor();
    for (let cycle = 0; cycle < 10; cycle++) {
      await button('资料柜').click();
      const dialog = page.getByRole('dialog', { name: '资料柜' });
      await dialog.getByRole('navigation', { name: '已保存文件' }).getByRole('button').first().click();
      await dialog.getByText(/丢失回执的那句话不能丢/).waitFor();
      await page.keyboard.press('Escape');
      await dialog.waitFor({ state: 'hidden' });
    }
    samples.push({ cycle: 'after-preview-close', ...await heap() });
    for (const width of [1440, 1024, 900, 720, 520]) {
      await page.setViewportSize({ width, height: 900 });
      await page.locator('.studio').evaluate(el => { el.scrollTop = 0; });
      const bounds = await page.locator('.studio').boundingBox();
      const fixed = await button('我的账号').boundingBox();
      if (!bounds || !fixed || bounds.y + bounds.height > fixed.y) throw new Error(`Fixed footer overlaps studio at ${width}`);
      if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)) throw new Error(`Horizontal overflow at ${width}`);
      await page.screenshot({ path: `output/playwright/p7-studio-${width}.png` });
    }
    if (errors.length) throw new Error(errors.join('\n'));
    return { tools: tools.length, cycles: 6, preview_cycles: 10, samples, real_model_used: false, native_desktop_checked: false };
  } finally {
    page.off('pageerror', onError);
    await cdp.detach();
  }
}
