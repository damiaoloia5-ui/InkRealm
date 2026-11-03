async page => {
  await page.reload();
  const button = name => page.getByRole('button', {name, exact:true});
  await button('开发配对').click();
  await page.getByLabel('回环地址').fill('http://127.0.0.1:53631');
  await page.getByLabel('临时会话').fill('fixture-author-browser');
  await button('连接').click();
  await Promise.race([page.getByLabel('资料库密码',{exact:true}).waitFor(), page.locator('.application-bar').waitFor()]);
  if (await page.getByLabel('资料库密码',{exact:true}).isVisible()) {
    await page.getByLabel('资料库密码',{exact:true}).fill('fixture-only-author-browser-password');
    await button('解锁书房').click();
  }
  await button('打开创作室').click();
  await button('潮汐来信 · 作者工具验收').click();
  await page.getByRole('heading',{name:'从这一步开始'}).waitFor();
  await page.setViewportSize({width:1440,height:1000});
  await page.getByRole('button',{name:/^我要开新书 /}).hover();
  const hovered = await page.getByRole('button',{name:/^我要开新书 /}).evaluate(el=>({background:getComputedStyle(el).backgroundImage,color:getComputedStyle(el).color}));
  if (!hovered.background.includes('linear-gradient') || hovered.color !== 'rgb(241, 236, 218)') throw Error('goal card hover is unreadable');
  await page.screenshot({path:'output/playwright/author-start.png',fullPage:true});
  const checks = ['four goal entry cards'];
  const tool = async name => {
    await page.waitForFunction(() => !Array.from(document.querySelectorAll('button')).find(b => b.textContent.trim() === '返回书库')?.disabled);
    await button('全部创作工具').click();
    await page.getByLabel('搜索创作工具').fill(name);
    await page.locator('.tool-results').getByRole('button',{name,exact:true}).click();
  };
  await page.getByRole('button',{name:/^我要继续写 /}).click();
  await page.getByRole('heading',{name:'创作导图',exact:true}).waitFor();
  await page.getByRole('button',{name:/ · \d+ 章$/}).first().click();
  await button('章节卡片').click();
  await button('去规划室编写大纲').click();
  await page.getByText('潮汐来信 · 作者工具验收',{exact:true}).first().waitFor();
  await button('返回书库').click();
  await page.getByRole('heading',{name:'从这一步开始'}).waitFor();
  checks.push('selected project survives planning round trip');
  await page.getByRole('button',{name:/01.*第 1 章 潮声/}).click();
  await tool('听书校稿');
  await button('标记这一段').click();
  await page.getByLabel('要改什么',{exact:true}).fill('核对门外人的动机');
  if (!await button('返回书库').isDisabled()) throw Error('unsaved mark does not guard navigation');
  await button('保存校稿标记').click();
  await page.getByText('已加密保存。',{exact:true}).waitFor();
  await tool('整理投稿');
  await page.getByLabel('到哪章结束').selectOption({label:'3 · 第 3 章 潮声'});
  await button('生成投稿预览').click();
  await page.getByText('预览已就绪。这里是固定版本的副本，请核对后保存。',{exact:true}).waitFor();
  const preview=await page.locator('.author-preview').innerText();
  if (!preview.includes('第1封信') || !preview.includes('第3封信')) throw Error('submission omitted chapter');
  let lost = true; const packets = [];
  await page.route('**/storage/exports', async route => {
    if (route.request().method() !== 'POST') return route.continue();
    packets.push(route.request().postDataJSON());
    if (lost) { lost = false; await route.fetch(); await route.abort('failed'); } else await route.continue();
  });
  await button('整套保存到资料柜').click();
  await page.getByRole('alert').filter({hasText:'已保存 0 份'}).waitFor();
  await button('整套保存到资料柜').click();
  await page.getByText(/份文件加密保存到资料柜/).waitFor();
  if (packets.length !== 5 || !packets[0].request_id || packets[0].request_id !== packets[1].request_id) throw Error('submission retry changed request or duplicated work');
  await page.unroute('**/storage/exports');
  checks.push('reading annotation and merged submission persisted; lost ACK retries same request');
  await tool('选题与多书对照');
  await page.getByLabel('榜单名称',{exact:true}).fill('合成验收榜');
  await page.getByLabel('来源网址',{exact:true}).fill('https://www.qidian.com/rank/yuepiao/');
  await page.getByLabel('榜单日期',{exact:true}).fill('2026-11-01');
  await page.getByLabel('已核对的榜单').fill('1 | 灯塔来信 | 都市\n2 | 海上微光 | 奇幻');
  await button('加入本书选题资料').click();
  await page.getByLabel('榜单日期',{exact:true}).fill('2026-11-02');
  await page.getByLabel('已核对的榜单').fill('2 | 灯塔来信 | 都市\n1 | 海上微光 | 奇幻');
  await button('加入本书选题资料').click();
  await page.getByRole('cell',{name:'上升 1',exact:true}).waitFor();
  await button('从这份榜单想选题').click();
  await page.getByRole('heading',{name:/剧情/}).first().waitFor();
  if (!await page.locator('textarea').evaluateAll(els=>els.some(e=>e.value.includes('合成验收榜') && e.value.includes('2026-11-02') && e.value.includes('不代表全站或实时趋势')))) throw Error('board source and scope missing from topic handoff');
  await tool('选题与多书对照');
  await page.getByLabel('我想写的故事').fill('守塔人发现未来寄来的求救信。');
  for (let i=0;i<2;i++) {
    await button('添加参考书').click();
    const card=page.locator('.author-card').last();
    await card.getByLabel('书名',{exact:true}).fill('参考书'+i);
    await card.getByLabel('来源网址',{exact:true}).fill('https://www.qidian.com/book/'+(100+i)+'/');
    await card.getByLabel('我想借鉴的写法').fill('悬念逐步揭示');
    await card.getByLabel('我的故事将怎样不同').fill('改为守塔人与海上救援的选择');
  }
  await button('带着参考设计新故事').click();
  await page.getByRole('heading',{name:/剧情/}).first().waitFor();
  if (!await page.locator('textarea').evaluateAll(els=>els.some(e=>e.value.includes('参考书0') && e.value.includes('未来寄来')))) throw Error('comparison not handed to story workshop');
  checks.push('dated board comparison, bounded topic design and multi-book handoff');
  await tool('封面与海报');
  await page.getByLabel('书名',{exact:true}).fill('潮汐不肯归还你');
  await page.getByLabel('作者',{exact:true}).fill('验收作者');
  await page.getByLabel('短简介',{exact:true}).fill('她守着最后一座灯塔，等一个不该回来的人。');
  await button('保存设计，稍后继续').click();
  await page.getByText('已加密保存。',{exact:true}).waitFor();
  await button('生成图片并保存').click();
  await page.getByText('图片已加密保存，可在资料柜预览。',{exact:true}).waitFor();
  await page.screenshot({path:'output/playwright/author-design.png',fullPage:true});
  for (const width of [1024,720]) {
    await page.setViewportSize({width,height:900});
    if (await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1)) throw Error('horizontal overflow at '+width);
  }
  await page.screenshot({path:'output/playwright/author-design-720.png',fullPage:true});
  await tool('听书校稿');
  if (!await page.getByLabel('要改什么',{exact:true}).first().inputValue().then(v=>v==='核对门外人的动机')) throw Error('annotation readback differs');
  checks.push('design PNG saved; narrow layouts; persisted annotation readback');
  return {checks,real_model_called:false,real_audio_audited:false};
}
