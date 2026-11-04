// Run after pairing the synthetic author_tools_browser_fixture and opening 导入与拆书.
// Input fixture: .cache/local-corpus-browser.txt, synthetic two-chapter text, first chapter >1000 characters with 灵石 and 山门.
async page => {
  const button = name => page.getByRole('button', {name, exact:true});
  const corpus = page.getByRole('region', {name:'本地资料检索',exact:true});
  const sent = [];
  const track = request => {
    if (/\/runs\/execute|\/ai\/chat|\/research-analysis\/check/.test(request.url())) sent.push(request.url());
  };
  page.on('request', track);
  try {
    const title = '本地检索合成验收' + Date.now();
    await page.getByLabel('文件（最多 16 MiB）',{exact:true}).setInputFiles('.cache/local-corpus-browser.txt');
    await page.getByLabel('书名',{exact:true}).fill(title);
    await page.getByLabel('我有权将此资料用于研究',{exact:true}).check();
    if (await page.getByLabel('允许后续模型分析发送至远端服务',{exact:true}).isChecked()) throw Error('remote permission unexpectedly enabled');
    await button('预览章节与覆盖范围').click();
    await page.getByLabel('已核对分章、作品身份与处理范围，保存此原件副本',{exact:true}).check();
    await button('确认导入研究库').click();
    await page.getByText('固定资料已保存，尚未调用模型。',{exact:true}).waitFor();
    await corpus.getByRole('button',{name:'整理这份资料',exact:true}).click();
    await corpus.getByText('整理完成，可以在本机查找原文了。',{exact:true}).waitFor();
    await corpus.getByRole('button',{name:'整理这份资料',exact:true}).click();
    await corpus.getByText('资料已整理过，直接复用，无需重复分析。',{exact:true}).waitFor();
    await corpus.getByLabel('查找关键词',{exact:true}).fill('灵石 山门');
    await corpus.getByRole('button',{name:'在本地查找',exact:true}).click();
    const match = corpus.locator('article');
    await match.locator('.local-research-preview').getByText(/她拿起灵石/).waitFor();
    if (await match.count() !== 1) throw Error('keyword search returned wrong chapter');
    await match.getByText('展开完整选段',{exact:true}).click();
    const excerpt = await match.locator('blockquote').innerText();
    await match.getByText('展开完整选段',{exact:true}).click();
    if (Array.from(excerpt).length > 1000) throw Error('excerpt exceeded local bound');
    await match.getByRole('button',{name:'查看并选用这段',exact:true}).click();
    await corpus.getByText('已打开这段原文；当前资料仅允许本地研究，不会发送给模型。',{exact:true}).waitFor();
    if (await page.getByLabel('资料原文',{exact:true}).inputValue() !== excerpt) throw Error('handoff expanded or changed source excerpt');
    await page.getByText('研究选段与案例库',{exact:true}).click();
    await page.getByText(/当前选段：章节 .*字符 0–1000/).waitFor();
    await page.getByText('研究选段与案例库',{exact:true}).click();
    await page.getByText('导入 TXT、EPUB 或作品交接包',{exact:true}).click();
    await corpus.scrollIntoViewIfNeeded();
    await page.screenshot({path:'output/playwright/local-corpus-desktop.png'});
    await page.setViewportSize({width:720,height:900});
    await corpus.scrollIntoViewIfNeeded();
    if (await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1)) throw Error('local research overflows narrow window');
    await page.screenshot({path:'output/playwright/local-corpus-narrow.png'});
    await page.setViewportSize({width:1440,height:1000});
    await page.getByText('撤回后续研究使用',{exact:true}).click();
    await page.getByLabel('撤回原因',{exact:true}).fill('合成验收：检查本地搜索撤回');
    await page.getByLabel('确认停用这份原件副本的后续分析',{exact:true}).check();
    await button('撤回资料使用').click();
    await page.getByText('已撤回后续研究使用，原件和历史记录保留。',{exact:true}).waitFor();
    await corpus.getByRole('button',{name:'在本地查找',exact:true}).click();
    await corpus.getByText(/没有找到可用选段/).waitFor();
    if (await corpus.locator('article').count()) throw Error('withdrawn source leaked into retrieval');
    if (sent.length) throw Error('local flow unexpectedly dispatched a model');
    return {local_import_and_index:true,restart_unit_test_separate:true,index_reuse:true,bounded_exact_excerpt:true,remote_permission_not_added:true,withdrawal:true,narrow_layout:true,model_requests:sent.length};
  } finally { page.off('request',track); }
}
