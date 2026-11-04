// Start with tools/folder_learning_browser_fixture.py --reviewed, in 设计剧情.
async page => {
  const writes=[];
  const record=request=>{if(request.method()==='POST')writes.push(request.url());};
  page.on('request',record);
  try {
    await page.getByText('参考已学写法（可选）',{exact:true}).click();
    await page.getByLabel('写法关键词',{exact:true}).fill('地图 目标');
    await page.getByLabel('写法类别',{exact:true}).selectOption('map');
    await page.getByRole('button',{name:'查找已学写法',exact:true}).click();
    await page.getByText('本地找到 1 条可用写法，本次查找未调用模型。',{exact:true}).waitFor();
    await page.getByRole('button',{name:'选用这条写法',exact:true}).click();
    const compact=page.getByLabel('仅引用写法、适用条件和反例，原文留在本地供核对',{exact:true});
    if(!await compact.isChecked())throw Error('new choice is not compact');
    const preview=page.getByText(/^复用 1 条已审核写法，材料约/);
    await preview.waitFor();
    const compactText=await preview.innerText();
    await page.getByText('查看原文依据与分析',{exact:true}).click();
    if(!(await page.locator('blockquote').innerText()).includes('山门'))throw Error('source evidence missing');
    await page.getByText('参考已学写法（可选）',{exact:true}).scrollIntoViewIfNeeded();
    await page.screenshot({path:'output/playwright/knowledge-reuse.png'});
    await compact.uncheck();
    await page.waitForFunction(()=>{const p=Array.from(document.querySelectorAll('p')).find(e=>e.textContent.startsWith('复用 1 条已审核写法'));const m=p?.textContent.match(/材料约 (\d+) 字符（完整依据为 (\d+) 字符/);return m&&m[1]===m[2];});
    await compact.check();
    await preview.waitFor();
    await page.getByLabel('写法关键词',{exact:true}).fill('不会命中的合成关键词');
    await page.getByRole('button',{name:'查找已学写法',exact:true}).click();
    await page.getByText('本地找到 0 条可用写法，本次查找未调用模型。',{exact:true}).waitFor();
    if(!await compact.isChecked())throw Error('search erased selection');
    await page.setViewportSize({width:720,height:900});
    if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1))throw Error('knowledge reuse overflow');
    await page.screenshot({path:'output/playwright/knowledge-reuse-narrow.png'});
    const unexpected=writes.filter(url=>!url.includes('/knowledge/search')&&!url.includes('/knowledge/preview'));
    if(unexpected.length)throw Error('unexpected writes '+unexpected.join(','));
    return {local_search:true,reviewed_only:true,compact_default:true,full_context_option:true,evidence_visible:true,selection_retained:true,model_calls:0,preview:compactText};
  } finally {page.off('request',record);}
}
