"use strict";
const element = id => document.getElementById(id);
let token = "", cid = "", prompt = null, retry = null;
function message(who, value, citations = []) {
    const item = document.createElement("li");
    const label = document.createElement("strong");
    label.textContent = who;
    item.className = who === "You" ? "user" : "assistant";
    item.append(label, document.createTextNode(value));
    for (const source of citations) {
        const citation = document.createElement("small");
        citation.textContent = source.document + " · page " + source.page;
        item.append(citation);
    }
    element("messages").append(item);
}
async function api(path, body, key) {
    const headers = {Authorization: "Bearer " + token, "Content-Type": "application/json"};
    if (key) headers["Idempotency-Key"] = key;
    const response = await fetch(path, {method: body ? "POST" : "GET", headers,
        body: body ? JSON.stringify(body) : undefined});
    const data = await response.json();
    if (!response.ok) {
        const error = new Error(typeof data.detail === "string" ? data.detail : "Invalid request.");
        error.status = response.status;
        throw error;
    }
    return data;
}
function show(data) {
    prompt = data.interrupts?.[0] || null;
    const approval = prompt?.value.type === "approval";
    element("decisions").hidden = !approval;
    element("compose").hidden = approval;
    if (prompt) message("Assistant", prompt.value.question);
    else if (data.result) message("Assistant", data.result.response, data.result.citations);
}
async function busy(task) {
    for (const button of document.querySelectorAll("button")) button.disabled = true;
    element("notice").textContent = "Working…";
    try { await task(); element("notice").textContent = ""; }
    catch (error) { element("notice").textContent = error.message; }
    finally { for (const button of document.querySelectorAll("button")) button.disabled = false; }
}
async function start(restore = false) {
    const saved = sessionStorage.getItem("company.conversation");
    let data;
    if (restore && saved) {
        try { data = await api("/conversations/" + saved); }
        catch (err) { if (err.status !== 404) throw err; }
    }
    if (!data) data = await api("/new_conversation", {});
    cid = data.conversation_id;
    sessionStorage.setItem("company.conversation", cid);
    retry = null;
    element("messages").replaceChildren();
    for (const turn of data.history || []) {
        message("You", turn.user_text);
        const previous = turn.response;
        if (previous.interrupts?.[0]?.id === data.interrupts?.[0]?.id && previous.interrupts) continue;
        if (previous.interrupts) message("Assistant", previous.interrupts[0].value.question);
        else if (previous.result) message("Assistant", previous.result.response, previous.result.citations);
    }
    element("question").value = "";
    show(data);
}
element("login").onsubmit = event => {
    event.preventDefault();
    busy(async () => {
        token = element("token").value.trim();
        const profile = await api("/me");
        element("welcome").textContent =
            `Hi ${profile.employee_name}, What's on your mind today?`;
        await start(true);
        element("token").value = "";
        element("login").hidden = true;
        element("chat").hidden = element("new").hidden = false;
        element("question").focus();
    });
};
element("new").onclick = () => busy(start);
async function submit(approved) {
    const text = element("question").value.trim();
    const body = approved === undefined ? {conversation_id: cid, message: text} : {approved};
    if (prompt) body.interrupt_id = prompt.id;
    const path = approved === undefined ? "/chat" : "/approval_status?conversation_id=" + cid;
    const fingerprint = path + JSON.stringify(body);
    if (retry?.fingerprint !== fingerprint) retry = {fingerprint, key: crypto.randomUUID()};
    try {
        const data = await api(path, body, retry.key);
        message("You", approved === undefined ? text : approved ? "Approve" : "Reject");
        element("question").value = "";
        retry = null;
        show(data);
    } catch (error) {
        if (error.status === 409) show(await api("/conversations/" + cid));
        throw error;
    }
}
element("compose").onsubmit = event => { event.preventDefault(); busy(() => submit()); };
element("approve").onclick = () => busy(() => submit(true));
element("reject").onclick = () => busy(() => submit(false));
