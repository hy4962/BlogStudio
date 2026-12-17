// Read-only Markdown export regression test (Node 18+).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname,"../app/web/app.js"),"utf8");
const start = source.indexOf("function markdownDownloadName(");
const end = source.indexOf("async function openArticle(", start);
assert(start >= 0 && end > start);
assert(source.includes('data-download-article="'+ "'+esc(a.path)+'" + '"'));
assert(source.includes('if(target.dataset.downloadArticle){await downloadSavedArticle(target.dataset.downloadArticle,target);return}'));
assert(source.includes('btn("下载 Markdown","downloadCurrentArticle"'));
const saved = "---\r\ntitle: \"测试文章\"\r\n---\r\n\r\n正文\n";
const draft = saved + "尚未保存！";
const articlePath = "posts/blog/example/index.md";
const files = [];
const messages = [];
const requestedPaths = [];
let blob;
const state={selected:articlePath,drafts:new Map([[articlePath,{path:articlePath,text:draft,saved}]])};
const context=vm.createContext({
  Blob,
  URL:{createObjectURL(b){blob=b;return "blob:fixture";},revokeObjectURL(){}},
  document:{
    body:{appendChild(){}},
    createElement(tag){assert.equal(tag,"a");return {style:{},click(){files.push({name:this.download,blob});},remove(){}};}
  },
  setTimeout(fn){fn();},
  aFor(p){assert.equal(p,articlePath);return {title:"测试文章",body:saved};},
  isLive(){return true;},
  async request(p){requestedPaths.push(p);return {text:saved};},
  titleOf(){return "测试文章";},
  toast(m){messages.push(m);},
  state,
});
vm.runInContext(source.slice(start,end),context);
(async()=>{
  assert.equal(context.markdownDownloadName("posts/a/index.md","中文:标题/非法?"),"中文_标题_非法_.md");
  assert.equal(context.markdownDownloadName("posts/a/index.mdx","CON"),"_CON.mdx");
  assert.equal(context.markdownDownloadName("posts/my-article/index.markdown",""),"my-article.markdown");
  const button={disabled:false};
  await context.downloadSavedArticle(articlePath,button);
  assert.equal(button.disabled,false);
  assert.deepEqual(requestedPaths,["/api/article?path="+encodeURIComponent(articlePath)]);
  assert.equal(files[0].name,"测试文章.md");
  assert.equal(await files[0].blob.text(),saved);
  context.downloadCurrentArticle();
  assert.equal(await files[1].blob.text(),draft);
  assert.equal(requestedPaths.length,1);
  assert.equal(state.drafts.get(articlePath).saved,saved);
  assert.equal(state.drafts.get(articlePath).text,draft);
  console.log("Markdown download tests passed");
})().catch(e=>{console.error(e);process.exitCode=1});
