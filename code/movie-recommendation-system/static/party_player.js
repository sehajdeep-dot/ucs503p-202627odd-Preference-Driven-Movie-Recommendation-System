/**
 * Party Mode Modular Video Player Adapters & Real-Time Synchronisation
 * Stage 5 Implementation: Shared Playback, Drift Correction, Chat, and Reactions.
 */

// Global YouTube API Ready Callback
let isYouTubeApiReady = false;
let ytReadyCallbacks = [];

window.onYouTubeIframeAPIReady = function() {
    isYouTubeApiReady = true;
    ytReadyCallbacks.forEach(cb => {
        try { cb(); } catch (e) { console.error("YT callback error:", e); }
    });
    ytReadyCallbacks = [];
};

function ensureYouTubeApi(callback) {
    if (window.YT && window.YT.Player) {
        callback();
        return;
    }
    ytReadyCallbacks.push(callback);
    if (!document.getElementById("youtube-iframe-api")) {
        const tag = document.createElement("script");
        tag.id = "youtube-iframe-api";
        tag.src = "https://www.youtube.com/iframe_api";
        const firstScriptTag = document.getElementsByTagName("script")[0];
        firstScriptTag.parentNode.insertBefore(tag, firstScriptTag);
    }
}

/**
 * BasePlayerAdapter
 * Provider-independent player interface contract.
 */
class BasePlayerAdapter {
    constructor(containerEl, onStateChange, onTimeUpdate) {
        this.containerEl = containerEl;
        this.onStateChange = onStateChange || (() => {});
        this.onTimeUpdate = onTimeUpdate || (() => {});
        this.isLoaded = false;
        this.currentSource = null;
    }

    async load(source, initialPosition = 0) {
        throw new Error("load() must be implemented by subclass");
    }

    play() {
        throw new Error("play() must be implemented by subclass");
    }

    pause() {
        throw new Error("pause() must be implemented by subclass");
    }

    seek(positionSeconds) {
        throw new Error("seek() must be implemented by subclass");
    }

    getCurrentPosition() {
        return 0;
    }

    getDuration() {
        return 0;
    }

    getPlaybackState() {
        return "PAUSED";
    }

    supportsPlaybackRate() {
        return false;
    }

    setPlaybackRate(rate) {
        // Optional
    }

    destroy() {
        if (this.containerEl) {
            this.containerEl.innerHTML = "";
        }
        this.isLoaded = false;
    }
}

/**
 * YouTubePlayerAdapter
 * Implements official YouTube IFrame Player API for permitted embeds.
 */
class YouTubePlayerAdapter extends BasePlayerAdapter {
    constructor(containerEl, onStateChange, onTimeUpdate) {
        super(containerEl, onStateChange, onTimeUpdate);
        this.player = null;
        this.initialPosition = 0;
        this.videoDuration = 0;
        this.pollTimer = null;
    }

    async load(source, initialPosition = 0) {
        this.currentSource = source;
        this.initialPosition = Math.max(0, initialPosition);

        return new Promise((resolve, reject) => {
            ensureYouTubeApi(() => {
                this.containerEl.innerHTML = '<div id="yt-player-element"></div>';

                const videoId = source.external_id;
                let startSeconds = Math.floor(this.initialPosition);

                this.player = new window.YT.Player("yt-player-element", {
                    videoId: videoId,
                    width: "100%",
                    height: "100%",
                    playerVars: {
                        autoplay: 0,
                        controls: 0, // Server-authoritative controls only
                        disablekb: 1,
                        enablejsapi: 1,
                        modestbranding: 1,
                        rel: 0,
                        start: startSeconds,
                        origin: window.location.origin
                    },
                    events: {
                        onReady: (event) => {
                            this.isLoaded = true;
                            try {
                                this.videoDuration = this.player.getDuration() || 0;
                                if (this.initialPosition > 0) {
                                    this.player.seekTo(this.initialPosition, true);
                                }
                            } catch (e) {
                                console.warn("YT onReady seek error:", e);
                            }
                            this._startPoll();
                            resolve(this);
                        },
                        onStateChange: (event) => {
                            let stateStr = "PAUSED";
                            if (event.data === window.YT.PlayerState.PLAYING) stateStr = "PLAYING";
                            else if (event.data === window.YT.PlayerState.PAUSED) stateStr = "PAUSED";
                            else if (event.data === window.YT.PlayerState.ENDED) stateStr = "ENDED";
                            this.onStateChange(stateStr);
                        },
                        onError: (error) => {
                            console.error("YouTube Player Error:", error);
                            reject(new Error(`YouTube playback error: ${error.data}`));
                        }
                    }
                });
            });
        });
    }

    _startPoll() {
        if (this.pollTimer) clearInterval(this.pollTimer);
        this.pollTimer = setInterval(() => {
            if (this.player && typeof this.player.getCurrentTime === "function") {
                try {
                    const pos = this.player.getCurrentTime() || 0;
                    const dur = this.player.getDuration() || 0;
                    if (dur > 0) this.videoDuration = dur;
                    this.onTimeUpdate(pos, this.videoDuration);
                } catch (e) {}
            }
        }, 500);
    }

    play() {
        if (this.player && typeof this.player.playVideo === "function") {
            try { this.player.playVideo(); } catch (e) {}
        }
    }

    pause() {
        if (this.player && typeof this.player.pauseVideo === "function") {
            try { this.player.pauseVideo(); } catch (e) {}
        }
    }

    seek(positionSeconds) {
        if (this.player && typeof this.player.seekTo === "function") {
            try { this.player.seekTo(Math.max(0, positionSeconds), true); } catch (e) {}
        }
    }

    getCurrentPosition() {
        if (this.player && typeof this.player.getCurrentTime === "function") {
            try { return this.player.getCurrentTime() || 0; } catch (e) {}
        }
        return 0;
    }

    getDuration() {
        if (this.player && typeof this.player.getDuration === "function") {
            try {
                const d = this.player.getDuration();
                if (d > 0) return d;
            } catch (e) {}
        }
        return this.videoDuration;
    }

    getPlaybackState() {
        if (this.player && typeof this.player.getPlayerState === "function") {
            try {
                const s = this.player.getPlayerState();
                if (s === window.YT.PlayerState.PLAYING) return "PLAYING";
                if (s === window.YT.PlayerState.ENDED) return "ENDED";
            } catch (e) {}
        }
        return "PAUSED";
    }

    supportsPlaybackRate() {
        return true;
    }

    setPlaybackRate(rate) {
        if (this.player && typeof this.player.setPlaybackRate === "function") {
            try { this.player.setPlaybackRate(rate); } catch (e) {}
        }
    }

    destroy() {
        if (this.pollTimer) clearInterval(this.pollTimer);
        if (this.player && typeof this.player.destroy === "function") {
            try { this.player.destroy(); } catch (e) {}
        }
        this.player = null;
        super.destroy();
    }
}

/**
 * HTML5VideoPlayerAdapter
 * Implements standard HTML5 Video for verified public-domain direct files.
 */
class HTML5VideoPlayerAdapter extends BasePlayerAdapter {
    constructor(containerEl, onStateChange, onTimeUpdate) {
        super(containerEl, onStateChange, onTimeUpdate);
        this.videoEl = null;
    }

    async load(source, initialPosition = 0) {
        this.currentSource = source;
        this.containerEl.innerHTML = "";

        const video = document.createElement("video");
        video.className = "party-html5-player";
        video.src = source.embed_url || source.canonical_url;
        video.preload = "auto";
        video.playsInline = true;
        video.controls = false; // Server-authoritative controls only
        video.style.width = "100%";
        video.style.height = "100%";
        video.style.borderRadius = "12px";
        video.style.backgroundColor = "#000";

        this.videoEl = video;
        this.containerEl.appendChild(video);

        return new Promise((resolve, reject) => {
            video.addEventListener("loadedmetadata", () => {
                this.isLoaded = true;
                if (initialPosition > 0) {
                    video.currentTime = initialPosition;
                }
                resolve(this);
            }, { once: true });

            video.addEventListener("error", (e) => {
                console.error("HTML5 Video Error:", e);
                reject(new Error("Failed to load video source."));
            }, { once: true });

            video.addEventListener("play", () => this.onStateChange("PLAYING"));
            video.addEventListener("pause", () => this.onStateChange("PAUSED"));
            video.addEventListener("ended", () => this.onStateChange("ENDED"));
            video.addEventListener("timeupdate", () => {
                this.onTimeUpdate(video.currentTime, video.duration || 0);
            });
        });
    }

    play() {
        if (this.videoEl) {
            this.videoEl.play().catch(e => console.warn("Video play error:", e));
        }
    }

    pause() {
        if (this.videoEl) {
            this.videoEl.pause();
        }
    }

    seek(positionSeconds) {
        if (this.videoEl) {
            this.videoEl.currentTime = Math.max(0, positionSeconds);
        }
    }

    getCurrentPosition() {
        return this.videoEl ? this.videoEl.currentTime : 0;
    }

    getDuration() {
        return this.videoEl ? (this.videoEl.duration || 0) : 0;
    }

    getPlaybackState() {
        if (!this.videoEl) return "PAUSED";
        if (this.videoEl.ended) return "ENDED";
        if (!this.videoEl.paused) return "PLAYING";
        return "PAUSED";
    }

    supportsPlaybackRate() {
        return true;
    }

    setPlaybackRate(rate) {
        if (this.videoEl) {
            this.videoEl.playbackRate = rate;
        }
    }

    destroy() {
        if (this.videoEl) {
            this.videoEl.pause();
            this.videoEl.removeAttribute("src");
            this.videoEl.load();
            this.videoEl = null;
        }
        super.destroy();
    }
}

/**
 * NullPlayerAdapter
 * Fallback when no verified embeddable source exists for the movie.
 */
class NullPlayerAdapter extends BasePlayerAdapter {
    async load(source, initialPosition = 0) {
        this.containerEl.innerHTML = `
            <div class="party-no-source-notice">
                <i class="bi bi-info-circle-fill" style="font-size: 2.2rem; color: #fbbf24;"></i>
                <h4>No Verified Embed Available</h4>
                <p>This movie does not have a verified, embeddable public stream in the catalogue.</p>
                <p style="font-size: 0.85rem; color: #a19ba1;">Use the official OTT links below to watch on Netflix, Prime Video, or JioHotstar.</p>
            </div>
        `;
        this.isLoaded = false;
        return this;
    }
    play() {}
    pause() {}
    seek() {}
}

/**
 * Adapter Factory
 */
function createPlayerAdapter(source, containerEl, onStateChange, onTimeUpdate) {
    if (!source) {
        return new NullPlayerAdapter(containerEl, onStateChange, onTimeUpdate);
    }
    if (source.provider === "youtube") {
        return new YouTubePlayerAdapter(containerEl, onStateChange, onTimeUpdate);
    }
    if (source.provider === "public_domain") {
        return new HTML5VideoPlayerAdapter(containerEl, onStateChange, onTimeUpdate);
    }
    return new NullPlayerAdapter(containerEl, onStateChange, onTimeUpdate);
}

/**
 * PartyPlaybackController
 * Coordinates server-authoritative state, drift detection, and user actions.
 */
class PartyPlaybackController {
    constructor() {
        this.roomCode = null;
        this.isHost = false;
        this.state = null;
        this.source = null;
        this.adapter = null;
        this.syncInterval = null;
        this.eventSource = null;
        this.lastReportedPosition = 0;
        this.isSeeking = false;
        this.isDriftAdjusting = false;

        // Drift configuration (seconds)
        this.DRIFT_TOLERANCE = 1.5;
        this.DRIFT_MODERATE = 4.0;
    }

    init(roomCode, isHost, initialPlaybackState, initialSource) {
        this.destroy();
        this.roomCode = roomCode;
        this.isHost = isHost;
        this.state = initialPlaybackState || null;
        this.source = initialSource || null;

        this._setupAdapter();
        this._startEventStream();
        this._startSyncLoop();
        this._updateUi();
    }

    _setupAdapter() {
        const container = document.getElementById("party-player-viewport");
        if (!container) return;

        if (this.adapter) {
            this.adapter.destroy();
            this.adapter = null;
        }

        this.adapter = createPlayerAdapter(
            this.source,
            container,
            (status) => this._onAdapterStateChange(status),
            (pos, dur) => this._onAdapterTimeUpdate(pos, dur)
        );

        const initialPos = this.state ? (this.state.expected_position || this.state.current_position_seconds || 0) : 0;
        this.adapter.load(this.source, initialPos).then(() => {
            console.log("Player adapter loaded successfully at", initialPos);
            if (this.state && this.state.playback_status === "PLAYING") {
                this.adapter.play();
            } else {
                this.adapter.pause();
            }
        }).catch(err => {
            console.warn("Adapter load warning:", err);
        });
    }

    _onAdapterStateChange(status) {
        console.log("Local adapter state changed:", status);
    }

    _onAdapterTimeUpdate(pos, dur) {
        this.lastReportedPosition = pos;
        this._updateTimeDisplay(pos, dur);
    }

    _startEventStream() {
        if (!this.roomCode) return;
        if (this.eventSource) this.eventSource.close();

        try {
            this.eventSource = new EventSource(`/party/${encodeURIComponent(this.roomCode)}/events`);

            this.eventSource.addEventListener("playback_update", (e) => {
                try {
                    const data = JSON.parse(e.data);
                    this.applyAuthoritativeState(data);
                } catch (err) {
                    console.error("Playback SSE parse error:", err);
                }
            });

            this.eventSource.addEventListener("chat_message", (e) => {
                try {
                    const msg = JSON.parse(e.data);
                    appendChatMessageToUi(msg);
                } catch (err) {}
            });

            this.eventSource.addEventListener("emoji_reaction", (e) => {
                try {
                    const reaction = JSON.parse(e.data);
                    renderFloatingReaction(reaction.emoji, reaction.sender_name);
                } catch (err) {}
            });

            this.eventSource.addEventListener("party_started", () => {
                if (typeof pollPartyRoom === "function") pollPartyRoom(this.roomCode);
            });

            this.eventSource.onerror = () => {
                // SSE error / disconnect: fallback short-poll will continue seamless operation
            };
        } catch (e) {
            console.warn("EventSource not available, fallback to polling:", e);
        }
    }

    _startSyncLoop() {
        if (this.syncInterval) clearInterval(this.syncInterval);
        this.syncInterval = setInterval(() => {
            this._checkDrift();
        }, 1000);
    }

    _checkDrift() {
        if (!this.adapter || !this.adapter.isLoaded || !this.state) return;
        if (this.isSeeking) return;

        const status = this.state.playback_status;
        if (status !== "PLAYING") return;

        const now = Date.now() / 1000.0;
        const serverTs = parseFloat(this.state.server_timestamp || now);
        const rate = parseFloat(this.state.playback_rate || 1.0);
        const anchorPos = parseFloat(this.state.current_position_seconds || 0.0);
        const duration = parseFloat(this.state.duration_seconds || this.adapter.getDuration() || 0.0);

        let expectedPos = anchorPos + ((now - serverTs) * rate);
        if (duration > 0 && expectedPos >= duration) {
            expectedPos = duration;
        }

        const actualPos = this.adapter.getCurrentPosition();
        const drift = Math.abs(actualPos - expectedPos);

        const syncPill = document.getElementById("party-sync-indicator");
        const syncText = document.getElementById("party-sync-text");

        if (drift <= this.DRIFT_TOLERANCE) {
            // In sync!
            if (this.isDriftAdjusting && this.adapter.supportsPlaybackRate()) {
                this.adapter.setPlaybackRate(1.0);
                this.isDriftAdjusting = false;
            }
            if (syncPill) syncPill.className = "party-sync-indicator in-sync";
            if (syncText) syncText.textContent = "In Sync";
        } else if (drift <= this.DRIFT_MODERATE) {
            // Moderate drift: gentle rate adjust if supported
            if (syncPill) syncPill.className = "party-sync-indicator syncing";
            if (syncText) syncText.textContent = "Syncing...";

            if (this.adapter.supportsPlaybackRate()) {
                this.isDriftAdjusting = true;
                if (actualPos < expectedPos) {
                    this.adapter.setPlaybackRate(1.1); // Speed up slightly to catch up
                } else {
                    this.adapter.setPlaybackRate(0.9); // Slow down slightly
                }
            } else {
                this.adapter.seek(expectedPos);
            }
        } else {
            // Large drift: authoritative seek
            if (syncPill) syncPill.className = "party-sync-indicator resyncing";
            if (syncText) syncText.textContent = "Resyncing...";
            console.log(`Large drift detected (${drift.toFixed(2)}s). Authoritative seek to ${expectedPos.toFixed(2)}s`);
            this.adapter.seek(expectedPos);
            if (this.isDriftAdjusting && this.adapter.supportsPlaybackRate()) {
                this.adapter.setPlaybackRate(1.0);
                this.isDriftAdjusting = false;
            }
        }
    }

    applyAuthoritativeState(newState) {
        if (!newState) return;
        this.state = newState;

        if (this.adapter && this.adapter.isLoaded) {
            const currentStatus = this.adapter.getPlaybackState();
            const targetStatus = newState.playback_status;

            if (targetStatus === "PLAYING" && currentStatus !== "PLAYING") {
                this.adapter.play();
            } else if (targetStatus === "PAUSED" && currentStatus !== "PAUSED") {
                this.adapter.pause();
            } else if (targetStatus === "ENDED") {
                this.adapter.pause();
            }

            // Check if seek occurred
            const now = Date.now() / 1000.0;
            const serverTs = parseFloat(newState.server_timestamp || now);
            const anchorPos = parseFloat(newState.current_position_seconds || 0.0);
            const expected = (targetStatus === "PLAYING") ? (anchorPos + (now - serverTs) * (newState.playback_rate || 1.0)) : anchorPos;

            const actual = this.adapter.getCurrentPosition();
            if (Math.abs(actual - expected) > this.DRIFT_TOLERANCE) {
                this.adapter.seek(expected);
            }
        }

        this._updateUi();
    }

    async sendHostCommand(command, params = {}) {
        if (!this.isHost || !this.roomCode) return;

        try {
            const body = {
                command: command,
                params: params,
                state_version: this.state ? this.state.state_version : undefined
            };

            const res = await fetch(`/party/${encodeURIComponent(this.roomCode)}/playback`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(body)
            });

            const data = await res.json();
            if (data.success && data.playback_state) {
                this.applyAuthoritativeState(data.playback_state);
            } else if (data.error) {
                alert(data.error);
            }
        } catch (e) {
            console.error("Host playback command error:", e);
        }
    }

    _updateUi() {
        const isPlaying = this.state && this.state.playback_status === "PLAYING";

        // Play/Pause button
        const playBtn = document.getElementById("party-play-pause-btn");
        if (playBtn) {
            playBtn.innerHTML = isPlaying
                ? '<i class="bi bi-pause-fill"></i> Pause'
                : '<i class="bi bi-play-fill"></i> Play';
        }

        // Host vs Viewer controls visibility
        const hostBar = document.getElementById("party-host-controls-bar");
        const viewerBar = document.getElementById("party-viewer-controls-bar");

        if (this.isHost) {
            if (hostBar) hostBar.style.display = "flex";
            if (viewerBar) viewerBar.style.display = "none";
        } else {
            if (hostBar) hostBar.style.display = "none";
            if (viewerBar) viewerBar.style.display = "flex";
        }

        // Source badge & attribution
        const sourceLabel = document.getElementById("party-source-label");
        const sourceLicense = document.getElementById("party-source-license");
        if (this.source) {
            if (sourceLabel) sourceLabel.textContent = `${this.source.provider.toUpperCase()} (${this.source.source_type})`;
            if (sourceLicense) sourceLicense.textContent = this.source.license_info || "";
        } else {
            if (sourceLabel) sourceLabel.textContent = "External OTT Stream";
            if (sourceLicense) sourceLicense.textContent = "OTT Provider Links Only";
        }
    }

    _updateTimeDisplay(pos, dur) {
        const timeDisplay = document.getElementById("party-current-time-display");
        const slider = document.getElementById("party-seek-slider");

        if (timeDisplay) {
            timeDisplay.textContent = `${formatTimeSeconds(pos)} / ${formatTimeSeconds(dur)}`;
        }

        if (slider && !this.isSeeking && dur > 0) {
            slider.max = Math.floor(dur);
            slider.value = Math.floor(pos);
        }
    }

    destroy() {
        if (this.syncInterval) clearInterval(this.syncInterval);
        if (this.eventSource) this.eventSource.close();
        if (this.adapter) this.adapter.destroy();
        this.adapter = null;
        this.eventSource = null;
        this.roomCode = null;
    }
}

function formatTimeSeconds(seconds) {
    if (!seconds || isNaN(seconds) || seconds < 0) return "0:00";
    const m = Math.floor(seconds / 60);
    const s = Math.floor(seconds % 60);
    return `${m}:${s < 10 ? '0' : ''}${s}`;
}

// Global controller instance
const partyController = new PartyPlaybackController();

// Global Floating Reactions Renderer
function renderFloatingReaction(emoji, senderName) {
    const layer = document.getElementById("party-reactions-floating-layer");
    if (!layer) return;

    const el = document.createElement("div");
    el.className = "floating-emoji-item";
    el.textContent = emoji;

    // Random horizontal position within layer
    const randLeft = Math.floor(10 + Math.random() * 80);
    el.style.left = `${randLeft}%`;

    layer.appendChild(el);
    setTimeout(() => {
        if (el.parentNode) el.parentNode.removeChild(el);
    }, 2800);
}

// Append Chat Message
function appendChatMessageToUi(msg) {
    const list = document.getElementById("party-chat-messages");
    if (!list) return;

    // Check duplicate
    if (document.getElementById(`chat-msg-${msg.id}`)) return;

    const row = document.createElement("div");
    row.id = `chat-msg-${msg.id}`;
    row.className = "party-chat-msg-row";

    const timeStr = msg.created_at ? new Date(msg.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '';

    row.innerHTML = `
        <div class="chat-msg-header">
            <span class="chat-sender-name">${msg.sender_name}</span>
            <span class="chat-timestamp">${timeStr}</span>
        </div>
        <div class="chat-msg-body">${msg.message_text}</div>
    `;

    list.appendChild(row);
    list.scrollTop = list.scrollHeight;
}
