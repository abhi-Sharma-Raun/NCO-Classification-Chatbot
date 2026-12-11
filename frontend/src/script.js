const API_BASE = import.meta.env.VITE_BACKEND_BASE_URL;

/* ---------------- STATE ---------------- */
let state = {
    sessionId: null,
    threadId: null,
    mode: "init", // init | start | resume | closed
    isProcessing: false,
    messages: []
};

let hasCompletedInitialWakeup = false;

const STORAGE_KEY = "nco_chat_state";

/* ---------------- DOM ---------------- */
const messagesDiv = document.getElementById("messages");
const input = document.getElementById("user-input");
const sendBtn = document.getElementById("send-btn");
const newChatBtn = document.getElementById("new-chat-btn");
const loader = document.getElementById("loading-indicator");
const coldLoader = document.getElementById("coldstart-indicator");
const form = document.getElementById("chat-form");

/* ---------------- STORAGE ---------------- */
function saveState() {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(state));
}

function loadState() {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return;
    try {
        const parsed = JSON.parse(raw);
        state.sessionId = parsed.sessionId ?? null;
        state.threadId = parsed.threadId ?? null;
        state.mode = parsed.mode || "init";
        state.messages = Array.isArray(parsed.messages) ? parsed.messages : [];
        state.isProcessing = false;
    } catch {
        sessionStorage.removeItem(STORAGE_KEY);
    }
}

/* ---------------- HELPERS ---------------- */
function normalizeErrorPayload(body, status) {
    // Supports:
    // 1) { detail: { err_type, error_message } }
    // 2) { err_type, error_message }
    // 3) { detail: "..." } / { error_message: "..." }
    const detailObj =
        body && typeof body.detail === "object" && body.detail !== null
            ? body.detail
            : null;

    const errType =
        detailObj?.err_type ||
        detailObj?.code ||
        body?.err_type ||
        body?.code ||
        (typeof body?.detail === "string" ? body.detail : null) ||
        `HTTP_${status}`;

    const errorMessage =
        detailObj?.error_message ||
        detailObj?.message ||
        body?.error_message ||
        (typeof body?.detail === "string" ? body.detail : null) ||
        body?.message ||
        "Request failed. Please try again.";

    return {
        errType,
        errorMessage,
        status
    };
}

function getNetworkErrorMessage(isTimeout = false) {
    if (typeof navigator !== "undefined" && navigator.onLine === false) {
        return "You appear to be offline. Please check your internet connection and try again.";
    }
    if (isTimeout) {
        return "The request timed out. Please check your connection and try again.";
    }
    return "Network error while reaching the server. Please check your connection and try again.";
}

/* ---------------- API ---------------- */
async function apiCall(path, options = {}, { timeoutMs = 120000} = {}) {
    if (typeof navigator !== "undefined" && navigator.onLine === false) {
        throw {
            errType: "OFFLINE",
            errorMessage: getNetworkErrorMessage(false),
            status: null
        };
    }

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);

    let response;
    try {
        response = await fetch(`${API_BASE}${path}`, {
            ...options,
            signal: controller.signal,
            headers: {
                "Content-Type": "application/json",
                "Session-Id": state.sessionId || "",
                ...(options.headers || {})
            }
        });
    } catch (err) {
        clearTimeout(timer);
        const isTimeout = err?.name === "AbortError" || err?.name === "TimeoutError";
        throw {
            errType: isTimeout ? "TIMEOUT_ERROR" : "NETWORK_ERROR",
            errorMessage: getNetworkErrorMessage(isTimeout),
            status: null
        };
    } finally {
        clearTimeout(timer);
    }

    let body = {};
    const rawText = await response.text();
    if (rawText) {
        try {
            body = JSON.parse(rawText);
        } catch {
            body = { message: rawText };
        }
    }

    if (!response.ok) {
        throw normalizeErrorPayload(body, response.status);
    }

    return body;
}

/* ---------------- ERROR HANDLER ---------------- */
function handleError(err) {
    console.error("API Error:", err);

    // Ensure cold-start banner is never shown on post-startup errors
    coldLoader.classList.add("hidden");
    state.isProcessing = false;
    loader.classList.add("hidden");
    saveState();

    const errType = err?.errType || err?.detail?.err_type || err?.detail?.detail || "UNKNOWN_ERROR";
    const message =
        err?.errorMessage ||
        err?.detail?.error_message ||
        err?.error_message ||
        "An unexpected error occurred. Please try again.";

    switch (errType) {
        case "OFFLINE":
        case "NETWORK_ERROR":
        case "TIMEOUT_ERROR":
            systemMessage(message);
            enableInput(state.mode !== "closed");
            break;

        case "TOKEN_EXCEEDED_ERROR":
            systemMessage(message || "My tokens have exceeded. Please try after 5 mins.");
            enableInput(state.mode !== "closed");
            break;

        case "GRAPH_EXECUTION_ERROR":
            systemMessage(
                `${message} (This can happen due to model/token limits or a graph failure. Please try again or start a new chat.)`
            );
            enableInput(state.mode !== "closed");
            newChatBtn.classList.remove("hidden");
            break;

        case "INVALID_SESSION_ID":
        case "MISSING_HEADER":
            enableInput(false);
            systemMessage(message || "Session expired. Please start a new session.");
            break;

        case "INVALID_THREAD_ID":
        case "THREAD_ID_NOT_FOUND":
        case "THREAD_ID_ALREADY_EXISTS":
            systemMessage(message);
            enableInput(false);
            newChatBtn.classList.remove("hidden");
            break;

        case "CLOSED_THREAD":
            state.mode = "closed";
            enableInput(false);
            newChatBtn.classList.remove("hidden");
            systemMessage(message || "This chat is closed. Please create a new chat.");
            saveState();
            break;

        case "DATABASE_ERROR":
            systemMessage(message || "There is a database problem right now. Please try again later.");
            enableInput(state.mode !== "closed");
            break;

        default:
            systemMessage(message);
            enableInput(state.mode !== "closed");
            break;
    }
}

/* ---------------- WAKEUP & SESSION ---------------- */
async function wakeBackendOnce() {
    if (hasCompletedInitialWakeup) return;

    coldLoader.classList.remove("hidden");
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 35000);

    try {
        await fetch(`${API_BASE}/`, {
            method: "GET",
            signal: controller.signal
        });
    } catch {
        // Ignore wake-up ping failure here; /create-new-session will report real errors cleanly
    } finally {
        clearTimeout(timer);
        hasCompletedInitialWakeup = true;
        coldLoader.classList.add("hidden");
    }
}

async function initSession() {
    try {
        await wakeBackendOnce();

        const data = await apiCall("/create-new-session", {
            method: "POST"
        });

        state.sessionId = data.session_id;
        state.threadId = data.thread_id;
        state.mode = "start";
        state.messages = [];

        saveState();
        clearMessages();
        systemMessage("Session created. Describe the job role.");
        enableInput(true);
    } catch (e) {
        coldLoader.classList.add("hidden");
        handleError(e);
    }
}

/* ---------------- CHAT ---------------- */
async function sendMessage(text) {
    if (state.mode === "closed") {
        systemMessage("This chat is closed. Please create a new chat.");
        newChatBtn.classList.remove("hidden");
        return;
    }

    addMessage("user", text);
    setProcessing(true);

    try {
        const endpoint = state.mode === "resume" ? "/resume" : "/start";

        const data = await apiCall(endpoint, {
            method: "PUT",
            body: JSON.stringify({
                thread_id: state.threadId,
                user_message: text
            })
        });

        if (data.result) {
            addMessage("bot", data.result);
        }

        if (data.status === "MORE_INFO") {
            state.mode = "resume";
            enableInput(true);
            newChatBtn.classList.remove("hidden");
        } else if (data.status === "MATCH_FOUND") {
            state.mode = "closed";
            enableInput(false);
            newChatBtn.classList.remove("hidden");
            systemMessage(
                "Match found! Please create a new chat to classify another role.",
                "match_found"
            );
        } else {
            console.log("chat status:", data.status);
            state.mode = "closed";
            enableInput(false);
            newChatBtn.classList.remove("hidden");
            systemMessage("This chat has ended. Please create a new chat to continue.");
        }

        saveState();
    } catch (e) {
        handleError(e);
    } finally {
        setProcessing(false);
    }
}

/* ---------------- UI ---------------- */
function renderMessage(role, text, variant = null) {
    const div = document.createElement("div");
    div.className = `message ${role}-message`;
    if (variant) {
        div.classList.add(`${variant}-message`);
    }

    if (variant === "match_found") {
        const badge = document.createElement("span");
        badge.className = "match-found-icon";
        badge.setAttribute("aria-hidden", "true");
        badge.textContent = "⚠️";

        const label = document.createElement("span");
        label.className = "match-found-text";
        label.textContent = text;

        div.append(badge, label);
    } else {
        div.textContent = text;
    }

    messagesDiv.appendChild(div);
    messagesDiv.scrollTop = messagesDiv.scrollHeight;
}

function addMessage(role, text, variant = null) {
    state.messages.push({ role, content: text, variant });
    saveState();
    renderMessage(role, text, variant);
}

function systemMessage(text, variant = null) {
    addMessage("system", text, variant);
}

function clearMessages() {
    messagesDiv.innerHTML = "";
}

function enableInput(on) {
    const canType = Boolean(on) && state.mode !== "closed" && !state.isProcessing;
    input.disabled = !canType;
    sendBtn.disabled = !canType;
}

function setProcessing(on) {
    state.isProcessing = on;
    loader.classList.toggle("hidden", !on);
    enableInput(!on);
}

/* ---------------- EVENTS ---------------- */
form.addEventListener("submit", e => {
    e.preventDefault();
    if (!input.value.trim() || state.isProcessing) return;
    const text = input.value.trim();
    input.value = "";
    sendMessage(text);
});

newChatBtn.addEventListener("click", async () => {
    try {
        setProcessing(true);

        const data = await apiCall("/create-new-chat", {
            method: "POST"
        });
        state.threadId = data.thread_id;
        state.mode = "start";
        state.messages = [];
        saveState();
        clearMessages();
        systemMessage("New chat started.");
        newChatBtn.classList.add("hidden");
        setProcessing(false);
        enableInput(true);
    } catch (e) {
        setProcessing(false);
        handleError(e);
    }
});

window.addEventListener("offline", () => {
    systemMessage("You went offline. Please check your internet connection.");
});

window.addEventListener("online", () => {
    systemMessage("Back online.");
});

window.addEventListener("DOMContentLoaded", () => {
    loadState();
    clearMessages();
    if (state.sessionId) {
        hasCompletedInitialWakeup = true;
        coldLoader.classList.add("hidden");
        state.messages.forEach(m => renderMessage(m.role, m.content, m.variant));
        enableInput(state.mode !== "closed");
        if (state.mode !== "start" || state.messages.length > 1) {
            newChatBtn.classList.remove("hidden");
        }
    } else {
        initSession();
    }
});
