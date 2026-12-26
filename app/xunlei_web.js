// 在迅雷官网读取分享、按需转存。登录、验证码和权限判断始终由官网处理。
// 两端只接收约定的结果，不取网页的 Cookie、登录令牌或验证票据。
async function readXunlei(request) {
    const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
    if (location.origin !== "https://pan.xunlei.com") return {error: "origin"};
    const {op, shareId, pass, folder, page, fileId, owner, name, bytes, digest, dir, backup} = request;
    const sharePage = ["list", "link", "stage"].includes(op);
    if (sharePage && location.pathname.replace(/\/$/, "") !== "/s/" + shareId)
        return {error: "origin"};
    if (!sharePage && !["account", "saved", "trash"].includes(op)) return {error: "operation"};
    let store;
    for (let n = 0; n < 100; n++) {
        store = window.$nuxt?.$store;
        if (store?.state.users && !store.state.users.isCheckingLogin &&
            (!sharePage || store.state.share?.shareInfo?.shareStatusName)) break;
        await wait(150);
    }
    if (!store?.state.users || store.state.users.isCheckingLogin) return {error: "timeout"};
    const user = () => store.getters["users/isLogin"] ? String(store.getters["users/userId"] || "") : "";
    const uid = user();
    if (op === "account") return {uid};
    if (owner && uid !== owner) return {error: "login"};
    const signedIn = () => !!owner && owner !== "0" && user() === owner;
    if (op !== "list" && !signedIn()) return {error: "login"};
    const validID = id => typeof id === "string" && id !== "0" && /^[A-Za-z0-9_+=-]{1,256}$/.test(id);
    if (["stage", "saved", "trash"].includes(op) &&
        (!validID(fileId) || !/^[A-Za-z0-9_-]{6,128}$/.test(shareId || "") ||
         !/^[a-f0-9]{40}$/i.test(digest || "") || !/^\d{1,19}$/.test(bytes || "") ||
         !name || typeof name !== "string" || name.length > 1024 || /[\x00-\x1f\x7f]/.test(name)))
        return {error: "operation"};
    const project = f => ({
        id: f.id, name: f.name, kind: f.kind, size: String(f.size ?? ""),
        modified: f.user_modified_time || f.modified_time || ""
    });
    const matches = f => f?.kind === "drive#file" && !f.trashed && f.name === name && String(f.size) === bytes;
    const sameHash = f => !!digest && f?.hash?.toLowerCase() === digest.toLowerCase();
    const tempName = "PanDL临时转存（可删除）";
    // 只检查根目录中的临时文件夹、该目录内的候选项。目录不完整时不能推断文件不存在。
    async function children(parent, foldersOnly = false) {
        const filters = {trashed: {eq: false}};
        if (foldersOnly) filters.kind = {eq: "drive#folder"};
        const files = [], seen = new Set();
        let next = "";
        do {
            if (seen.has(next) || seen.size > 100 || !signedIn()) throw new Error();
            const token = next;
            seen.add(token);
            next = "";
            const page = await store.dispatch("drive/getFolders", {
                parent_id: parent, limit: 200, filters, page_token: token, onNextPageToken: t => next = t || ""
            });
            if (!Array.isArray(page) || (!page.length && next)) throw new Error();
            for (const f of page) {
                const item = store.state.drive.all[f.id];
                if (!item || item.id !== f.id) throw new Error();
                files.push(item);
            }
        } while (next);
        return files;
    }

    const rootDir = d => d?.kind === "drive#folder" && d.name === tempName && !d.trashed &&
        validID(d.id) && (!d.parent_id || d.parent_id === "0") && String(d.user_id) === owner && !d.space;
    async function tempFolder(create) {
        const dirs = (await children("", true)).filter(f => f.name === tempName);
        if (dirs.length === 1 && rootDir(dirs[0])) return dirs[0].id;
        if (!create || dirs.length || !signedIn()) return "";
        const made = await store.dispatch("drive/addNewFolder", {parentId:"", name:tempName, space:""});
        return rootDir(made?.file) ? made.file.id : "";
    }

    async function ownFile(id) {
        const batch = await store.dispatch("drive/batchGetFileInfo", {ids:[id]});
        if (!Array.isArray(batch?.files)) throw new Error();
        const entry = batch.files.find(f => f.id === id);
        if (!entry || entry.trashed || entry.space || String(entry.user_id) !== owner) return null;
        await store.dispatch("drive/getFileInfo", id);
        const file = store.state.drive.all[id];
        if (!file || file.id !== id || file.trashed || file.space || file.user_id !== owner || !signedIn())
            return null;
        return {entry, file};
    }

    async function checkCopy(parent, id) {
        if (!validID(id) || !validID(parent) || id === parent || fileId === id || fileId === parent) return null;
        const copy = await ownFile(id);
        if (!copy || copy.entry.params?.share_id !== shareId || !matches(copy.entry) ||
            !matches(copy.file) || !sameHash(copy.file) || copy.entry.parent_id !== parent || copy.file.parent_id !== parent)
            return null;
        return copy.file;
    }

    async function useCopy() {
        if (!validID(dir) || !validID(backup) || dir === backup || backup === fileId || dir === fileId)
            return {error:"retained"};
        if (await tempFolder(false) !== dir) return {error:"retained"};
        const entries = await children(dir);
        if (!entries.some(f => f.id === backup)) {
            // 文件也可能已被用户移走，不能只凭原目录中不可见就当作清理成功。
            const current = await store.dispatch("drive/batchGetFileInfo", {ids:[backup]});
            if (!signedIn() || !Array.isArray(current?.files)) return {error:"network"};
            return current.files.some(v => v.id === backup && !v.trashed)
                ? {error:"retained"} : {error:"missing"};
        }
        const file = await checkCopy(dir, backup);
        if (!file || !signedIn()) return {error:"retained"};
        if (op === "saved") {
            return file.web_content_link ? {status:"OK", url:file.web_content_link} : {error:"noLink"};
        }
        // 只把核对过的一份副本移入回收站。不删目录，不按文件名删除，不清空回收站。
        await store.dispatch("drive/trashFile", backup);
        const after = await store.dispatch("drive/batchGetFileInfo", {ids:[backup]});
        if (!signedIn() || !Array.isArray(after?.files) || after.files.some(v => v.id === backup && !v.trashed))
            return {error:"network"};
        return {status:"OK"};
    }

    let submitted = false;
    async function stageCopy(file, root) {
        if (file.id !== fileId || !matches(file) || !sameHash(file)) return {error:"changed"};
        const parent = await tempFolder(true);
        if (!parent || parent === fileId) return {error:"conflict"};
        const before = await children(parent);
        // 同名文件可能是另一项仍在进行的下载，它随时可能被原任务清理。续传只凭自己的回执。
        if (before.some(f => f.name === name)) return {error:"conflict"};
        if (!signedIn()) return {error:"login"};
        submitted = true;
        const result = await store.dispatch("share/postRestore", {
            parent_id:parent, specify_parent_id:true, share_id:shareId, pass_code_token:root.pass_code_token,
            ancestor_ids:[], file_ids:[fileId]
        });
        if (result?.share_status !== "OK" || !["RESTORE_START", "RESTORE_COMPLETE"].includes(result.restore_status))
            return {error:"restore"};
        // 官网有时把目录编号放在 file_id，将原件和副本的映射放在 trace_file_ids。
        // 只接受本次单文件转存的确切对应关系，不用名字、时间或编号子串认领。
        function returnedCopy(id) {
            if (result.file_id === id) return true;
            if (result.file_id !== parent || !validID(result.restore_task_id) ||
                String(result.params?.total_count) !== "1") return false;
            let trace = result.params.trace_file_ids;
            if (typeof trace === "string") {
                try { trace = JSON.parse(trace); } catch { return false; }
            }
            if (!trace || typeof trace !== "object" || Array.isArray(trace)) return false;
            const pairs = Object.entries(trace);
            if (pairs.length !== 1) return false;
            const [[left, right]] = pairs;
            return left === fileId && right === id;
        }
        const ids = new Set(before.map(f => f.id));
        for (let step=0; step<12; step++) {
            if (step) await wait(1000);
            const found = (await children(parent)).filter(f => f.name === name && !ids.has(f.id));
            if (!found.length) continue;
            if (found.length !== 1 || !await checkCopy(parent, found[0].id)) return {error:"retained"};
            return {status:"OK", dir:parent, backup:found[0].id, owned:returnedCopy(found[0].id)};
        }
        return {error:"restore"};
    }

    try {
        if (op === "saved" || op === "trash") return await useCopy();
        const common = {share_id: shareId, limit: 100, scene: "NORMAL"};
        const root = await store.dispatch("share/getShare", {params: {
            ...common, pass_code: pass || "", page_token: folder ? "" : page || ""
        }});
        if (root?.share_status !== "OK") return {status: root?.share_status || "UNKNOWN"};
        const params = {...common, pass_code_token: root.pass_code_token,
                        parent_id: folder || "", page_token: page || ""};
        if (op === "list") {
            const result = folder ? await store.dispatch("share/getDetail", {params}) : root;
            if (result?.share_status !== "OK" || !Array.isArray(result.files))
                return {status: result?.share_status || "UNKNOWN"};
            return {status: "OK", title: root.title, next: result.next_page_token || "",
                    files: result.files.map(project)};
        }
        if (!owner || user() !== owner) return {error: "login"};
        const f = await store.dispatch("share/getShareFileInfo", {
            share_id: shareId, file_id: fileId, folder_id: folder || "", pass_code_token: root.pass_code_token
        });
        if (user() !== owner) return {error: "login"};
        if (!f?.id || f.id !== fileId) return {error: "file"};
        if (op === "stage") return await stageCopy(f, root);
        let url = f.web_content_link || "";
        if (!url && String(f.user_id) === owner) {
            const own = await ownFile(fileId);
            if (own && own.file.name === f.name && String(own.file.size) === String(f.size) &&
                f.hash && own.file.hash === f.hash) url = own.file.web_content_link || "";
        }
        return {status: "OK", file: project(f), digest: f.hash || "", url};
    } catch (e) {
        const kind = e?.error || e?.response?.data?.error;
        if (submitted && !(typeof kind === "string" && /space_not_enough|quota_exceeded|space_insufficient/.test(kind)))
            return {error: "restore"};
        if (kind === "unauthenticated" || kind === "invalid_token") return {error: "login"};
        if (typeof kind === "string" && kind.includes("captcha")) return {error: "verify"};
        if (typeof kind === "string" && /space_not_enough|quota_exceeded|space_insufficient/.test(kind))
            return {error: "space"};
        if (op === "stage") return {error: "restore"};
        return {error: "network"};
    }
}
