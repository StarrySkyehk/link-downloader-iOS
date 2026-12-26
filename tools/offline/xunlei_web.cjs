// 两端共用的网页脚本。模拟官网回执，测试归属判断，不连接网络。
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const script = fs.readFileSync(path.resolve(__dirname, '../../app/xunlei_web.js'), 'utf8');

function site() {
    const request = {owner:'88', shareId:'SampleShare', fileId:'original', name:'test.bin',
                     bytes:'32', digest:'ab'.repeat(20), dir:'trial', backup:'copy'};
    const folder = {kind:'drive#folder', name:'PanDL临时转存（可删除）', id:'trial', user_id:'88'};
    const original = {kind:'drive#file', id:'original', name:'test.bin', size:32, hash:request.digest};
    const copy = {...original, id:'copy', user_id:'88', parent_id:'trial', params:{share_id:'SampleShare'},
                  web_content_link:'https://example.invalid/sample'};
    const receipt = {share_status:'OK', restore_status:'RESTORE_COMPLETE', file_id:'trial', restore_task_id:'task',
                     params:{total_count:'1', trace_file_ids: JSON.stringify({original:'copy'})}};
    const changes = [];
    const children = [];
    const store = {
        getters:{'users/isLogin':true, 'users/userId':'88'},
        state:{users:{}, share:{shareInfo:{shareStatusName:'OK'}}, drive:{all:{trial:folder,copy}}},
        async dispatch(op,arg) {
            switch(op) {
                case 'share/getShare': return {share_status:'OK', pass_code_token:'s'};
                case 'share/getShareFileInfo': return original;
                case 'drive/getFolders': return arg.parent_id === '' ? [folder] : children;
                case 'share/postRestore':
                    changes.push(['restore',arg.file_ids.join(','),arg.parent_id]);
                    children.push(copy);
                    return receipt;
                case 'drive/batchGetFileInfo': return {files:[copy]};
                case 'drive/getFileInfo': return;
                case 'drive/trashFile':
                    changes.push(['recycle',arg]);
                    copy.trashed=true;
                    return;
                default: throw Error('unexpected operation');
            }
        }
    };
    const location = {origin:'https://pan.xunlei.com', pathname:'/s/SampleShare'};
    const run = vm.runInNewContext('(' + script + ')', {
        window:{$nuxt:{$store:store}}, location, setTimeout: fn=>fn()
    });
    return {request,folder,original,copy,changes,receipt,children,store,location,
            go:(op,extra={})=>run({...request,op,...extra})};
}

async function test() {
    const ok = site();
    assert.equal((await ok.go('stage')).owned,true);
    assert.equal((await ok.go('saved')).url,ok.copy.web_content_link);
    assert.equal((await ok.go('stage')).error,'conflict');
    assert.equal((await ok.go('trash')).status,'OK');
    assert.deepEqual(ok.changes,[['restore','original','trial'],['recycle','copy']]);
    for(const trace of ['not-json','copy','{"copy":"original"}','{"original":"other"}',
            '{"original":"copy","other":"second"}','{"original":"copyXYZ"}',null,[]]) {
        const s = site();
        s.receipt.params.trace_file_ids=trace;
        assert.equal((await s.go('stage')).owned,false);
    }
    for(const change of [s=>s.receipt.params.total_count='2',s=>s.receipt.file_id='other',
            s=>s.receipt.restore_task_id='',s=>s.receipt.file_id='original']) {
        const s=site();
        change(s);
        assert.equal((await s.go('stage')).owned,false);
    }
    const direct=site();
    direct.receipt.file_id='copy';
    assert.equal((await direct.go('stage')).owned,true);
    for(const change of [
        s=>s.folder.name='renamed', s=>s.copy.space='other', s=>s.copy.user_id='89',
        s=>s.copy.name='renamed.bin', s=>s.copy.hash='0'.repeat(40), s=>s.copy.size=33,
        s=>s.copy.parent_id='other', s=>s.copy.params.share_id='other', s=>s.request.backup='original',
        s=>s.request.dir='other', s=>s.request.owner='89', s=>s.location.origin='https://example.invalid',
        s=>s.children.length=0, s=>s.store.getters['users/isLogin']=false]) {
        const s=site();
        s.children.push(s.copy);
        change(s);
        assert.ok(['retained','origin','login'].includes((await s.go('trash')).error));
        assert.deepEqual(s.changes,[]);
    }
    const stale=site();
    stale.copy.trashed=true;
    assert.equal((await stale.go('trash')).error,'missing');
    assert.deepEqual(stale.changes,[]);
    const modified=site();
    modified.original.hash='0'.repeat(40);
    assert.equal((await modified.go('stage')).error,'changed');
    assert.deepEqual(modified.changes,[]);
}
test().catch(err=>{ console.error(err); process.exitCode=1; });
