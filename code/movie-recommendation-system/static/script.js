
// Backwards-compatible aliases for auth modal entry points
function openLoginModal() {
    openLogin();
}
function openSignupModal() {
    openSignup();
}
window.openLoginModal = openLoginModal;
window.openSignupModal = openSignupModal;

// =========================================================
// CURSOR SPOTLIGHT
// A soft flashlight glow that follows the pointer.
// =========================================================

if (
    window.matchMedia &&
    window.matchMedia("(hover: hover) and (pointer: fine)").matches
) {
    document.addEventListener("mousemove", function (event) {
        document.body.classList.add("spotlight-active");
        document.documentElement.style.setProperty("--mx", event.clientX + "px");
        document.documentElement.style.setProperty("--my", event.clientY + "px");
    });
}

// =========================================================
// GLOBAL STATE
// =========================================================

let allGenres = [
    "Action",
    "Adventure",
    "Animation",
    "Comedy",
    "Crime",
    "Drama",
    "Fantasy",
    "Horror",
    "Romance",
    "Sci-Fi"
];

let discoverPage = 1;
let selectedDiscoverGenre = null;
let currentGroupMembers = [];
const recommendationQueues = {};
let currentUser = null;
let familiarWatchlist = [];
window.currentMovieMode = "familiar";
window.userMovieListCache = [];

// =========================================================
// INITIALIZATION
// =========================================================

document.addEventListener("DOMContentLoaded", async function () {
    fetchAvailableGenres();
    await checkLogin();
    setupMovieModalWatcher();
    loadTrendingBanner();
    loadOttProviderShelves();

    // Check query params for auth triggers
    const urlParams = new URLSearchParams(window.location.search);
    if (urlParams.get("auth") === "signup") {
        openSignup();
    } else if (urlParams.get("auth") === "login") {
        openLogin();
    }
});

// =========================================================
// GENRES & ICONS
// =========================================================

const genreIcons = {
    "Action": "bi-lightning-charge-fill",
    "Adventure": "bi-compass-fill",
    "Animation": "bi-stars",
    "Comedy": "bi-emoji-laughing-fill",
    "Crime": "bi-search",
    "Drama": "bi-mask",
    "Fantasy": "bi-magic",
    "Horror": "bi-emoji-dizzy-fill",
    "Romance": "bi-heart-fill",
    "Sci-Fi": "bi-rocket-takeoff-fill",
    "Thriller": "bi-exclamation-triangle-fill",
    "Mystery": "bi-question-circle-fill",
    "Documentary": "bi-camera-reels-fill",
    "Musical": "bi-music-note-beamed",
    "Western": "bi-sun-fill",
    "War": "bi-shield-shaded"
};

const genreDescriptions = {
    "Action": "High-octane explosions and heroics.",
    "Adventure": "Epic journeys and uncharted lands.",
    "Animation": "Imaginative animated storytelling.",
    "Comedy": "Laugh-out-loud humor and wit.",
    "Crime": "Underworld drama and detectives.",
    "Drama": "Powerful human stories and emotion.",
    "Fantasy": "Mythical beasts and ancient magic.",
    "Horror": "Spines chilling in the dark.",
    "Romance": "Passion, heartbreak and true love.",
    "Sci-Fi": "Future tech, cosmos and mysteries.",
    "Thriller": "Tension and suspense.",
    "Mystery": "Clues, secrets and twists."
};

function genreIconMarkup(genre) {
    const iconClass = genreIcons[genre] || "bi-film";
    return `<i class="bi ${iconClass}"></i>`;
}

async function fetchAvailableGenres() {
    try {
        const response = await fetch("/genres");
        const data = await response.json();
        if (data && Array.isArray(data.genres) && data.genres.length > 0) {
            // Keep the main 10 for discover card pages, but support all for group selection
            const top10 = [
                "Action", "Adventure", "Animation", "Comedy", "Crime",
                "Drama", "Fantasy", "Horror", "Romance", "Sci-Fi"
            ];
            allGenres = top10.filter(g => data.genres.includes(g));
            data.genres.forEach(g => {
                if (!allGenres.includes(g) && allGenres.length < 10) {
                    allGenres.push(g);
                }
            });
        }
    } catch (e) {
        console.warn("Using default genre list:", e);
    }
    renderDiscoverGenres();
}

// =========================================================
// SECTION NAVIGATION
// =========================================================

function showSection(sectionId) {
    const sections = document.querySelectorAll(".section");
    sections.forEach(function (section) {
        section.classList.remove("active");
    });

    const targetSection = document.getElementById(sectionId);
    if (targetSection) {
        targetSection.classList.add("active");
        window.scrollTo({ top: 0, behavior: "smooth" });
    }

    // Stop party polling if leaving party section
    if (sectionId !== "party-section" && partyPollInterval) {
        clearInterval(partyPollInterval);
        partyPollInterval = null;
    }

    // Sync navbar active item
    const navItems = {
        "home-section": "nav-item-home",
        "discover-section": "nav-item-discover",
        "group-section": "nav-item-group",
        "party-section": "nav-item-party",
        "watchlist-section": "nav-item-watchlist",
        "liked-section": "nav-item-liked",
        "profile-section": "nav-item-profile",
        "familiar-section": "nav-item-familiar"
    };

    document.querySelectorAll(".app-navbar .nav-link").forEach(function (btn) {
        btn.classList.remove("active");
    });

    const activeNavId = navItems[sectionId];
    if (activeNavId) {
        const activeBtn = document.getElementById(activeNavId);
        if (activeBtn) {
            activeBtn.classList.add("active");
        }
    }
}

function goHome() {
    showSection("home-section");
}

function showDiscover() {
    showSection("discover-section");
}

function openDiscover() {
    showDiscover();
}

function showFamiliar() {
    showSection("familiar-section");
    const resultsContainer = document.getElementById("familiar-results");
    if (resultsContainer && !resultsContainer.hasChildNodes() && currentUser) {
        getFamiliarRecommendations();
    }
}

function openFamiliar() {
    showFamiliar();
}

function showPartyMode() {
    showSection("party-section");
}

function showIndividual() {
    showSection("individual-choice-section");
}

function showGroup() {
    showSection("group-section");
}

function showWatchlistSection() {
    if (!currentUser) {
        alert("Please login first to view your Watchlist.");
        openLogin();
        return;
    }
    showSection("watchlist-section");
    loadWatchlist();
}

function showLikedMoviesSection() {
    if (!currentUser) {
        alert("Please login first to view your Liked Movies.");
        openLogin();
        return;
    }
    showSection("liked-section");
    loadLikedMovies();
}

function showProfileSection() {
    if (!currentUser) {
        alert("Please login first to view your Profile.");
        openLogin();
        return;
    }
    showSection("profile-section");
    loadProfileData();
}

function showTasteInsights() {
    if (!currentUser) {
        alert("Please login first to view Taste Insights.");
        openLogin();
        return;
    }
    showSection("profile-section");
    loadProfileData();
    setTimeout(() => {
        document.getElementById("taste-insights-card")?.scrollIntoView({ behavior: "smooth" });
    }, 150);
}

// =========================================================
// DISCOVER VISUAL GENRE SELECTION
// =========================================================

function renderDiscoverGenres() {
    const grid1 = document.getElementById("discover-grid-1");
    const grid2 = document.getElementById("discover-grid-2");

    if (!grid1 || !grid2) return;

    grid1.innerHTML = "";
    grid2.innerHTML = "";

    const page1Genres = allGenres.slice(0, 5);
    const page2Genres = allGenres.slice(5, 10);

    page1Genres.forEach(function (genre) {
        grid1.appendChild(createGenreCard(genre));
    });

    page2Genres.forEach(function (genre) {
        grid2.appendChild(createGenreCard(genre));
    });

    updateDiscoverNavigation();
}

function createGenreCard(genre) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "visual-genre-card";
    card.dataset.genre = genre;

    if (selectedDiscoverGenre === genre) {
        card.classList.add("selected");
    }

    const description = genreDescriptions[genre] || "Discover great movies in this genre.";

    card.innerHTML = `
        <div class="genre-icon">
            ${genreIconMarkup(genre)}
        </div>
        <span class="genre-title">
            ${escapeHTML(genre)}
        </span>
        <span class="genre-description">
            ${escapeHTML(description)}
        </span>
    `;

    card.addEventListener("click", function () {
        document.querySelectorAll(".visual-genre-card").forEach(function (c) {
            c.classList.remove("selected");
        });
        card.classList.add("selected");
        selectedDiscoverGenre = genre;
    });

    return card;
}

function nextDiscoverGenres() {
    if (discoverPage < 2) {
        discoverPage = 2;
        updateDiscoverNavigation();
    }
}

function previousDiscoverGenres() {
    if (discoverPage > 1) {
        discoverPage = 1;
        updateDiscoverNavigation();
    }
}

function updateDiscoverNavigation() {
    const p1 = document.getElementById("discover-page-1");
    const p2 = document.getElementById("discover-page-2");
    const indicator = document.getElementById("discover-page-indicator");
    const prev = document.getElementById("discover-prev");
    const next = document.getElementById("discover-next");

    if (!p1 || !p2) return;

    if (discoverPage === 1) {
        p1.classList.add("active");
        p2.classList.remove("active");
        if (indicator) indicator.textContent = "1 / 2";
        if (prev) prev.disabled = true;
        if (next) next.disabled = false;
    } else {
        p1.classList.remove("active");
        p2.classList.add("active");
        if (indicator) indicator.textContent = "2 / 2";
        if (prev) prev.disabled = false;
        if (next) next.disabled = true;
    }
}

// =========================================================
// OTT PROVIDER CANONICAL NORMALIZATION & MATCHING
// =========================================================

function movieMatchesOttProvider(providers, targetPlatform) {
    if (!targetPlatform || targetPlatform === "all" || targetPlatform.toLowerCase() === "all platforms") {
        return true;
    }

    if (!Array.isArray(providers) || providers.length === 0) {
        return false;
    }

    const target = targetPlatform.toLowerCase().trim();

    for (const p of providers) {
        const rawName = (typeof p === "string" ? p : (p.name || p.provider_name || "")).toLowerCase().trim();
        if (!rawName) continue;

        // 1. Netflix
        if (target === "netflix") {
            if (rawName.includes("netflix")) return true;
        }

        // 2. Amazon Prime Video
        else if (target === "amazon prime video" || target === "prime video" || target === "amazon prime") {
            if (rawName.includes("amazon prime") || rawName.includes("prime video")) {
                if (rawName.includes("channel")) {
                    const isOtherChannel = [
                        "sony pictures", "lionsgate", "mgm plus", "paramount", "amc"
                    ].some(ch => rawName.includes(ch));
                    if (isOtherChannel) continue;
                }
                return true;
            }
        }

        // 3. JioHotstar
        else if (target === "jiohotstar" || target === "hotstar" || target === "disney+ hotstar" || target === "disney hotstar" || target === "jiocinema") {
            const clean = rawName.replace(/[\s\+\-_]/g, "");
            if (["jiohotstar", "hotstar", "disneyhotstar", "jiocinema"].some(h => clean.includes(h))) {
                return true;
            }
        }

        // 4. ZEE5
        else if (target === "zee5" || target === "zee 5") {
            const clean = rawName.replace(/[\s\+\-_]/g, "");
            if (clean.includes("zee5")) return true;
        }

        // 5. Sony LIV
        else if (target === "sony liv" || target === "sonyliv") {
            const clean = rawName.replace(/[\s\+\-_]/g, "");
            if (rawName.includes("amazon")) continue; // Avoid 'Sony Pictures Amazon Channel'
            if (clean.startsWith("sonyliv") || rawName === "sony liv" || rawName.includes("sony liv")) {
                return true;
            }
        }

        // 6. Apple TV
        else if (target === "apple tv" || target === "appletv" || target === "apple tv+" || target === "apple tv plus") {
            const clean = rawName.replace(/[\s\+\-_]/g, "");
            if (clean.includes("appletv") || rawName.includes("apple tv")) {
                return true;
            }
        }

        else {
            if (rawName.includes(target)) return true;
        }
    }

    return false;
}

// =========================================================
// MULTI-STAGE FILTERING (RATING + OTT FILTER COMBINED)
// =========================================================

function applyFilters(mode) {
    let containerId, ratingFilterId, ottFilterId;

    if (mode === "familiar") {
        containerId = "familiar-results";
        ratingFilterId = "familiar-rating-filter";
        ottFilterId = "familiar-ott-filter";
    } else if (mode === "discover") {
        containerId = "discover-results";
        ratingFilterId = "discover-rating-filter";
        ottFilterId = "discover-ott-filter";
    } else if (mode === "group") {
        containerId = "group-results";
        ratingFilterId = "group-rating-filter";
        ottFilterId = "group-ott-filter";
    } else {
        return;
    }

    const queue = recommendationQueues[containerId];
    if (!queue || !queue.allMovies) return;

    const ratingFilter = document.getElementById(ratingFilterId);
    const ottFilter = document.getElementById(ottFilterId);

    const minRating = ratingFilter ? Number(ratingFilter.value) || 0 : 0;
    const selectedOtt = ottFilter ? ottFilter.value : "all";

    const originalMovies = queue.allMovies || [];

    const filtered = originalMovies.filter(function (movie) {
        // 1. Rating Filter
        if (minRating > 0) {
            const r = Number(movie.tmdb_rating);
            if (Number.isNaN(r) || r < minRating) {
                return false;
            }
        }

        // 2. OTT Platform Filter
        if (selectedOtt && selectedOtt !== "all") {
            const providers = Array.isArray(movie.streaming_providers) ? movie.streaming_providers : [];
            if (!movieMatchesOttProvider(providers, selectedOtt)) {
                return false;
            }
        }

        return true;
    });

    queue.movies = filtered;
    queue.currentPage = 0;
    queue.activeRatingFilter = minRating;
    queue.activeOttFilter = selectedOtt;

    renderRecommendationPage(containerId);
}

function applyRatingFilter(mode) {
    applyFilters(mode);
}

function applyOttFilter(mode) {
    applyFilters(mode);
}

// =========================================================
// FAMILIAR RECOMMENDATIONS
// =========================================================

async function getFamiliarRecommendations() {
    const resultsContainer = document.getElementById("familiar-results");
    resultsContainer.innerHTML = `
        <div class="loading">
            Fetching your familiar recommendations...
        </div>
    `;

    const genres = ["Action", "Drama", "Comedy"];

    try {
        const response = await fetch("/recommend", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                genres: genres,
                mode: "familiar",
                top_n: 24
            })
        });

        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.error || "Recommendation request failed.");
        }

        renderMovieCards(data.recommendations || [], resultsContainer, "familiar");

    } catch (error) {
        console.error(error);
        resultsContainer.innerHTML = `
            <div class="error">
                Failed to fetch familiar recommendations. Please try again.
            </div>
        `;
    }
}

// =========================================================
// DISCOVER RECOMMENDATIONS
// =========================================================

async function getDiscoverRecommendations() {
    const resultsContainer = document.getElementById("discover-results");

    if (!selectedDiscoverGenre) {
        alert("Please select a genre first!");
        return;
    }

    resultsContainer.innerHTML = `
        <div class="loading">
            Exploring new titles in ${escapeHTML(selectedDiscoverGenre)}...
        </div>
    `;

    try {
        const response = await fetch("/recommend", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                genres: [selectedDiscoverGenre],
                mode: "discover",
                discover_genre: selectedDiscoverGenre,
                top_n: 24
            })
        });

        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.error || "Recommendation request failed.");
        }

        renderMovieCards(data.recommendations || [], resultsContainer, "discover");

    } catch (error) {
        console.error(error);
        resultsContainer.innerHTML = `
            <div class="error">
                Failed to fetch recommendations. Please try again.
            </div>
        `;
    }
}

// =========================================================
// VIBE SEARCH (DISCOVER MODE)
// =========================================================

async function searchByVibe(query) {
    const input = document.getElementById("vibe-search-input");
    const vibe = (query || (input ? input.value : "")).trim();

    if (!vibe) {
        alert("Please enter a vibe or mood (e.g. cozy feel-good, mind-bending, dark thriller)!");
        return;
    }

    if (input) {
        input.value = vibe;
    }

    const resultsContainer = document.getElementById("discover-results");
    resultsContainer.innerHTML = `
        <div class="loading">
            <i class="bi bi-sparkles"></i> Curating recommendations for vibe: "${escapeHTML(vibe)}"...
        </div>
    `;

    try {
        const response = await fetch(`/vibe-search?vibe=${encodeURIComponent(vibe)}&top_n=24`);
        const data = await response.json();

        if (!response.ok || !data.success) {
            throw new Error(data.error || "Vibe search failed.");
        }

        renderMovieCards(data.recommendations || [], resultsContainer, "discover");

    } catch (error) {
        console.error("Vibe Search Error:", error);
        resultsContainer.innerHTML = `
            <div class="error">
                Failed to find movies for this vibe. Please try another vibe description.
            </div>
        `;
    }
}

function quickVibeSearch(vibeName) {
    const input = document.getElementById("vibe-search-input");
    if (input) {
        input.value = vibeName;
    }
    searchByVibe(vibeName);
}

// =========================================================
// GROUP MODE
// =========================================================

function addGroupMember() {
    addMember();
}

function addMember() {
    const container = document.getElementById("group-members-container") || document.getElementById("members-container");
    if (!container) return;

    const memberId = Date.now() + Math.floor(Math.random() * 1000);
    currentGroupMembers.push(memberId);

    const memberDiv = document.createElement("div");
    memberDiv.className = "member-card";
    memberDiv.id = `member-${memberId}`;

    const genreButtons = allGenres.map(function (genre) {
        return `
            <button
                type="button"
                class="group-genre-button"
                data-genre="${escapeHTML(genre)}"
                onclick="toggleGroupGenre(this)"
            >
                ${genreIconMarkup(genre)}
                ${escapeHTML(genre)}
            </button>
        `;
    }).join("");

    memberDiv.innerHTML = `
        <div class="member-header">
            <input
                type="text"
                class="member-name"
                placeholder="Member Name (e.g. Alex)"
                required
            >
            <button
                type="button"
                class="remove-member-button"
                onclick="removeMember('${memberId}')"
                title="Remove Member"
            >
                <i class="bi bi-trash-fill"></i>
            </button>
        </div>
        <p class="group-genre-prompt">Select what this member wants to watch:</p>
        <div class="group-genre-grid">
            ${genreButtons}
        </div>
    `;

    container.appendChild(memberDiv);
}

function removeMember(memberId) {
    const card = document.getElementById(`member-${memberId}`);
    if (card) {
        card.remove();
        currentGroupMembers = currentGroupMembers.filter(id => String(id) !== String(memberId));
    }
}

function toggleGroupGenre(button) {
    button.classList.toggle("selected");
}

async function getGroupRecommendations() {
    const resultsContainer = document.getElementById("group-results");
    let memberCards = document.querySelectorAll("#group-members-container .member-card");
    if (memberCards.length === 0) {
        memberCards = document.querySelectorAll("#members-container .member-card");
    }

    if (memberCards.length === 0) {
        alert("Please add at least one member!");
        return;
    }

    const allSelectedGenres = [];

    for (const card of memberCards) {
        const nameInput = card.querySelector(".member-name");
        const name = nameInput ? nameInput.value.trim() : "";

        if (!name) {
            alert("Please enter a name for every member.");
            return;
        }

        const selectedButtons = card.querySelectorAll(".group-genre-button.selected");
        if (selectedButtons.length === 0) {
            alert(`Please select at least one genre for ${name}.`);
            return;
        }

        selectedButtons.forEach(function (button) {
            const genre = button.dataset.genre;
            if (!allSelectedGenres.includes(genre)) {
                allSelectedGenres.push(genre);
            }
        });
    }

    resultsContainer.innerHTML = `
        <div class="loading">
            Finding consensus movies for your group...
        </div>
    `;

    try {
        const response = await fetch("/recommend", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                genres: allSelectedGenres,
                mode: "group",
                top_n: 24
            })
        });

        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.error || "Group recommendation failed.");
        }

        renderMovieCards(data.recommendations || [], resultsContainer, "group");

    } catch (error) {
        console.error(error);
        resultsContainer.innerHTML = `
            <div class="error">
                Failed to fetch group recommendations.
            </div>
        `;
    }
}

// =========================================================
// RENDERING MOVIE CARDS & PAGINATION
// =========================================================

function renderMovieCards(movies, container, mode) {
    container.innerHTML = "";

    const queueId = container.id;
    recommendationQueues[queueId] = {
        movies: movies || [],
        allMovies: movies || [],
        currentPage: 0,
        mode: mode,
        activeRatingFilter: 0,
        activeOttFilter: "all"
    };

    // Apply currently active filters in the UI
    applyFilters(mode);
}

function renderRecommendationPage(containerId) {
    const queue = recommendationQueues[containerId];
    const container = document.getElementById(containerId);
    if (!queue || !container) return;

    // Remove any previous grid or navigation
    const existingGrid = container.querySelector(".movie-results-grid");
    const existingNav = container.querySelector(".recommendation-navigation");
    const existingEmpty = container.querySelector(".no-results");
    if (existingGrid) existingGrid.remove();
    if (existingNav) existingNav.remove();
    if (existingEmpty) existingEmpty.remove();

    // Empty state handling
    if (!queue.movies || queue.movies.length === 0) {
        const isOttFiltered = queue.activeOttFilter && queue.activeOttFilter !== "all";
        const emptyDiv = document.createElement("div");
        emptyDiv.className = "no-results ott-empty-state";

        if (isOttFiltered) {
            emptyDiv.innerHTML = `
                <div class="empty-icon"><i class="bi bi-film"></i></div>
                <h3>No movies available on this OTT platform.</h3>
                <p>Try selecting "All Platforms" or adjusting your rating filter to see more movies.</p>
            `;
        } else if (queue.activeRatingFilter && queue.activeRatingFilter > 0) {
            emptyDiv.innerHTML = `
                <div class="empty-icon"><i class="bi bi-star"></i></div>
                <h3>No movies match your minimum rating of ${queue.activeRatingFilter}.</h3>
                <p>Try lowering your minimum rating threshold.</p>
            `;
        } else {
            emptyDiv.innerHTML = `
                <div class="empty-icon"><i class="bi bi-search"></i></div>
                <h3>No recommendations found.</h3>
                <p>Try selecting other genres to explore more movies.</p>
            `;
        }

        container.appendChild(emptyDiv);
        return;
    }

    const start = queue.currentPage * 4;
    const end = start + 4;
    const pageMovies = queue.movies.slice(start, end);

    const grid = document.createElement("div");
    grid.className = "movie-results-grid";

    pageMovies.forEach(function (movie) {
        grid.appendChild(createMovieCard(movie, queue.mode));
    });

    container.appendChild(grid);

    const totalPages = Math.ceil(queue.movies.length / 4);

    if (totalPages > 1) {
        const navigation = document.createElement("div");
        navigation.className = "recommendation-navigation";

        const previous = document.createElement("button");
        previous.type = "button";
        previous.className = "recommendation-nav-button";
        previous.textContent = "← Previous 4";
        previous.disabled = queue.currentPage === 0;
        previous.addEventListener("click", function () {
            previousRecommendationPage(containerId);
        });

        const pageInfo = document.createElement("span");
        pageInfo.className = "recommendation-page-info";
        pageInfo.innerHTML = `
            Showing ${start + 1}–${Math.min(end, queue.movies.length)} of ${queue.movies.length}
            <br>
            Page ${queue.currentPage + 1} / ${totalPages}
        `;

        const next = document.createElement("button");
        next.type = "button";
        next.className = "recommendation-nav-button";
        next.textContent = "Next 4 →";
        next.disabled = queue.currentPage >= totalPages - 1;
        next.addEventListener("click", function () {
            nextRecommendationPage(containerId);
        });

        navigation.appendChild(previous);
        navigation.appendChild(pageInfo);
        navigation.appendChild(next);
        container.appendChild(navigation);
    }
}

function nextRecommendationPage(containerId) {
    const queue = recommendationQueues[containerId];
    if (!queue) return;

    const totalPages = Math.ceil(queue.movies.length / 4);
    if (queue.currentPage < totalPages - 1) {
        queue.currentPage++;
        renderRecommendationPage(containerId);
    }
}

function previousRecommendationPage(containerId) {
    const queue = recommendationQueues[containerId];
    if (!queue) return;

    if (queue.currentPage > 0) {
        queue.currentPage--;
        renderRecommendationPage(containerId);
    }
}

// =========================================================
// MOVIE CARD CREATION
// =========================================================

function createMovieCard(movie, mode) {
    const card = document.createElement("div");
    card.className = "movie-card";

    const score = movie.match_score !== undefined && movie.match_score !== null
        ? Math.round(Number(movie.match_score) * 100)
        : 0;

    const hasPoster = movie.poster && movie.poster !== "None" && movie.poster !== "null";

    let posterHTML = hasPoster
        ? `
            <div class="movie-poster-wrapper">
                <img
                    src="${escapeAttribute(movie.poster)}"
                    alt="${escapeAttribute(movie.title || "Movie")}"
                    class="movie-poster"
                >
                <div class="movie-poster-placeholder">
                    <span>🎬</span>
                </div>
            </div>
        `
        : `
            <div class="movie-poster-wrapper">
                <div class="movie-poster-placeholder visible">
                    <span>🎬</span>
                </div>
            </div>
        `;

    const rating = movie.tmdb_rating !== null && movie.tmdb_rating !== undefined && movie.tmdb_rating !== ""
        ? `TMDB ${movie.tmdb_rating}/10`
        : "Rating unavailable";

    card.innerHTML = `
        ${posterHTML}
        <div class="movie-card-content">
            <h3>${escapeHTML(movie.title || "Movie")}</h3>
            <div class="match-score">${score}% Match</div>
            <div class="movie-tmdb-rating">${escapeHTML(rating)}</div>
            <p class="movie-genres">${escapeHTML(movie.genres || "")}</p>
            <div class="movie-card-actions">
                <button
                    type="button"
                    class="movie-action-button like-button"
                    title="Like this movie"
                >
                    <i class="bi bi-hand-thumbs-up-fill"></i> Like
                </button>
                <button
                    type="button"
                    class="movie-action-button dislike-button"
                    title="Dislike this movie"
                >
                    <i class="bi bi-hand-thumbs-down-fill"></i> Dislike
                </button>
            </div>
            <p class="movie-card-click">Click to view details →</p>
        </div>
    `;

    // Poster fallback error handler
    const posterImg = card.querySelector(".movie-poster");
    if (posterImg) {
        posterImg.addEventListener("error", function () {
            posterImg.style.display = "none";
            const placeholder = card.querySelector(".movie-poster-placeholder");
            if (placeholder) placeholder.classList.add("visible");
        });
    }

    // Like button
    const likeButton = card.querySelector(".like-button");
    if (likeButton) {
        likeButton.addEventListener("click", function (event) {
            event.stopPropagation();
            likeMovie(movie, likeButton);
        });
    }

    // Dislike button
    const dislikeButton = card.querySelector(".dislike-button");
    if (dislikeButton) {
        dislikeButton.addEventListener("click", function (event) {
            event.stopPropagation();
            dislikeMovie(movie, dislikeButton);
        });
    }

    // Clicking card opens details
    card.addEventListener("click", function (event) {
        if (!event.target.closest(".movie-card-actions")) {
            openMovieModal(movie, mode);
        }
    });

    return card;
}

// =========================================================
// MOVIE DETAILS MODAL & STREAMING INTEGRATION
// =========================================================

function openMovieModal(movie, providerContext) {
    const modal = document.getElementById("movie-modal");
    if (!modal) return;

    const poster = document.getElementById("movie-detail-poster");
    const title = document.getElementById("movie-detail-title");
    const meta = document.getElementById("movie-detail-meta");
    const overview = document.getElementById("movie-detail-overview");
    const reason = document.getElementById("movie-detail-reason");

    if (poster) {
        if (movie.poster && movie.poster !== "None" && movie.poster !== "null") {
            poster.style.display = "block";
            poster.src = movie.poster;
        } else {
            poster.removeAttribute("src");
            poster.style.display = "none";
        }
    }

    if (title) {
        title.textContent = movie.title || movie.movie_title || "Movie";
    }

    if (meta) {
        const parts = [];
        if (movie.release_date || movie.release_year) parts.push(movie.release_date || movie.release_year);
        if (movie.genres) parts.push(movie.genres);
        if (movie.tmdb_rating && movie.tmdb_rating !== "N/A") {
            parts.push(`TMDB ${movie.tmdb_rating}/10`);
        }
        meta.textContent = parts.join(" • ");
    }

    if (overview) {
        overview.textContent = movie.overview || "Movie description unavailable.";
    }

    if (reason) {
        if (movie.explanation && String(movie.explanation).trim()) {
            reason.textContent = movie.explanation;
        } else {
            reason.textContent = `Matches your preference for ${movie.genres || "this genre"}.`;
        }
    }

    // PART 4: Setup single Watch Now button (NO multi-provider list)
    setupWatchNowButton(movie, providerContext);

    modal.classList.add("active");
    modal.style.display = "flex";
}


function closeMovieModal() {
    const modal = document.getElementById("movie-modal");
    if (modal) {
        modal.classList.remove("active");
        modal.style.display = "none";
    }
}

function setupMovieModalWatcher() {
    const modal = document.getElementById("movie-modal");
    if (!modal) return;

    modal.addEventListener("click", function (event) {
        if (event.target === modal) {
            closeMovieModal();
        }
    });

    document.addEventListener("keydown", function (event) {
        if (event.key === "Escape") {
            closeMovieModal();
            const reminder = document.getElementById("movie-feedback-prompt");
            if (reminder) reminder.remove();
        }
    });
}

async function loadWatchNowSources(movie) {
    const container = document.getElementById("movie-detail-streaming");
    const note = document.getElementById("movie-detail-streaming-note");
    if (!container) return;

    const tmdbId = movie.tmdb_id || movie.tmdbId;
    if (!tmdbId) return;

    try {
        const response = await fetch(`/streaming/${encodeURIComponent(tmdbId)}`);
        const data = await response.json();

        if (data.success && Array.isArray(data.providers) && data.providers.length > 0) {
            container.innerHTML = "";
            data.providers.forEach(function (provider) {
                if (!provider || !provider.web_url) return;

                const item = document.createElement("div");
                item.className = "watch-provider-item";

                const info = document.createElement("div");
                info.className = "watch-provider-info";

                const name = document.createElement("strong");
                name.textContent = provider.name || "Streaming Provider";

                const type = document.createElement("span");
                type.textContent = provider.type || "Watch";
                type.className = "watch-provider-type";

                info.appendChild(name);
                info.appendChild(type);

                const btn = document.createElement("button");
                btn.type = "button";
                btn.className = "watch-now-button";
                btn.innerHTML = `<i class="bi bi-play-fill"></i> Watch Now`;
                btn.addEventListener("click", function (e) {
                    e.preventDefault();
                    e.stopPropagation();
                    startWatchNow(movie, provider.web_url);
                });

                item.appendChild(info);
                item.appendChild(btn);
                container.appendChild(item);
            });

            if (note) {
                note.textContent = data.attribution || "Streaming availability in India provided by Watchmode.";
            }
        }
    } catch (e) {
        console.warn("Could not load direct watch links:", e);
    }
}

async function startWatchNow(movie, providerUrl) {
    if (!providerUrl) return;

    const movieId = String(movie.movieId || movie.movie_id || "");

    if (currentUser && movieId) {
        try {
            await fetch("/watch-started", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    movie_id: movieId,
                    movie_title: movie.title || "Movie",
                    tmdb_id: movie.tmdb_id || movie.tmdbId || "",
                    poster: movie.poster || "",
                    tmdb_rating: movie.tmdb_rating || "",
                    overview: movie.overview || ""
                })
            });
            sessionStorage.setItem("show_movie_feedback_after_watch", "true");
        } catch (e) {
            console.error(e);
        }
    }

    window.open(providerUrl, "_blank", "noopener,noreferrer");
}

// =========================================================
// AUTHENTICATION & USER PROFILE
// =========================================================

function showAuthLanding() {
    const landing = document.getElementById("auth-landing");
    if (landing) landing.style.display = "flex";
}

function hideAuthLanding() {
    const landing = document.getElementById("auth-landing");
    if (landing) landing.style.display = "none";
}

function showLoginForm() {
    const loginForm = document.getElementById("login-form");
    const signupForm = document.getElementById("signup-form");
    if (loginForm) loginForm.style.display = "block";
    if (signupForm) signupForm.style.display = "none";
}

function showSignupForm() {
    const loginForm = document.getElementById("login-form");
    const signupForm = document.getElementById("signup-form");
    if (loginForm) loginForm.style.display = "none";
    if (signupForm) signupForm.style.display = "block";
}

function openLogin() {
    showLoginForm();
    showAuthLanding();
}

function openSignup() {
    showSignupForm();
    showAuthLanding();
}

function closeAuthModal() {
    hideAuthLanding();
}

async function loginUser(event) {
    if (event) event.preventDefault();

    const emailInput = document.getElementById("login-email");
    const passwordInput = document.getElementById("login-password");
    const email = emailInput ? emailInput.value.trim() : "";
    const password = passwordInput ? passwordInput.value : "";

    if (!email || !password) {
        alert("Please enter both email and password.");
        return;
    }

    try {
        const response = await fetch("/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ email: email, password: password })
        });

        const data = await response.json();
        if (!response.ok || !data.success) {
            alert(data.error || "Login failed.");
            return;
        }

        ++authSequence;
        currentUser = data.user || null;
        updateAuthUI();
        hideAuthLanding();
        loadOttProviderShelves();

        if (emailInput) emailInput.value = "";
        if (passwordInput) passwordInput.value = "";

    } catch (error) {
        console.error(error);
        alert("Unable to login right now. Please try again.");
    }
}

async function signupUser(event) {
    if (event) event.preventDefault();

    const nameInput = document.getElementById("signup-name");
    const emailInput = document.getElementById("signup-email");
    const passwordInput = document.getElementById("signup-password");

    const name = nameInput ? nameInput.value.trim() : "";
    const email = emailInput ? emailInput.value.trim() : "";
    const password = passwordInput ? passwordInput.value : "";

    if (!name || !email || !password) {
        alert("Please fill in all fields.");
        return;
    }

    if (password.length < 6) {
        alert("Password must be at least 6 characters.");
        return;
    }

    try {
        const response = await fetch("/signup", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name: name, email: email, password: password })
        });

        const data = await response.json();
        if (!response.ok || !data.success) {
            alert(data.error || "Signup failed.");
            return;
        }

        ++authSequence;
        currentUser = data.user || null;
        updateAuthUI();
        hideAuthLanding();
        loadOttProviderShelves();

        if (nameInput) nameInput.value = "";
        if (emailInput) emailInput.value = "";
        if (passwordInput) passwordInput.value = "";

        // First-time signup -> trigger Sticky-Note Taste Onboarding!
        if (currentUser && currentUser.onboarding_completed === false) {
            setTimeout(() => {
                startOnboarding(false);
            }, 300);
        }

    } catch (error) {
        console.error(error);
        alert("Unable to create account. Please try again.");
    }
}

let authSequence = 0;

async function logoutUser() {
    const seq = ++authSequence;
    try {
        await fetch("/logout", { method: "POST" });
    } catch (e) {
        console.error(e);
    }
    currentUser = null;
    updateAuthUI();
    document.getElementById("profile-menu")?.classList.remove("open");
    loadOttProviderShelves();
    goHome();
}

async function checkLogin() {
    const seq = ++authSequence;
    try {
        const response = await fetch("/me");
        const data = await response.json();
        if (seq !== authSequence) {
            // Newer auth change has already taken place
            return;
        }
        if (data.logged_in && data.user) {
            currentUser = data.user;
        } else {
            currentUser = null;
        }
        updateAuthUI();
    } catch (e) {
        console.warn("Could not check login status:", e);
    }
}

function updateAuthUI() {
    const accountBar = document.getElementById("user-account-bar");
    const loginBtn = document.getElementById("nav-login-btn") || document.getElementById("login-button");
    const nameSpan = document.getElementById("logged-user-name");
    const menuName = document.getElementById("profile-menu-name");
    const menuEmail = document.getElementById("profile-menu-email");
    const avatarLetter = document.getElementById("profile-avatar-letter");
    const menuAvatar = document.getElementById("profile-menu-avatar");
    const homeGreeting = document.getElementById("home-greeting");
    const homeGreetingSub = document.getElementById("home-greeting-sub");
    const landing = document.getElementById("auth-landing");

    if (currentUser) {
        const initial = (currentUser.name && currentUser.name.trim() ? currentUser.name.trim()[0] : "U").toUpperCase();
        const firstName = currentUser.name ? currentUser.name.trim().split(" ")[0] : "Movie Lover";

        if (landing) landing.style.display = "none";
        if (accountBar) accountBar.style.display = "flex";
        if (loginBtn) loginBtn.style.display = "none";
        if (nameSpan) nameSpan.textContent = currentUser.name || "User";
        if (menuName) menuName.textContent = currentUser.name || "User";
        if (menuEmail) menuEmail.textContent = currentUser.email || "My Account";
        if (avatarLetter) avatarLetter.textContent = initial;
        if (menuAvatar) menuAvatar.textContent = initial;

        if (homeGreeting) homeGreeting.textContent = `Hey, ${firstName}! 🍿`;
        if (homeGreetingSub) homeGreetingSub.textContent = "Your personalized movie discovery dashboard is ready.";

        loadPendingWatchReminder();
    } else {
        if (accountBar) accountBar.style.display = "none";
        if (loginBtn) loginBtn.style.display = "inline-flex";
        if (avatarLetter) avatarLetter.textContent = "";
        if (menuAvatar) menuAvatar.textContent = "";
        if (nameSpan) nameSpan.textContent = "";
        if (menuName) menuName.textContent = "";
        if (menuEmail) menuEmail.textContent = "";
        if (homeGreeting) homeGreeting.textContent = "Hey, Movie Lover! 🎬";
        if (homeGreetingSub) homeGreetingSub.textContent = "Find something you'll love — or discover something new.";
    }
}

function toggleProfileMenu() {
    const menu = document.getElementById("profile-menu");
    if (menu) menu.classList.toggle("open");
}

// =========================================================
// FEEDBACK & WATCHLIST
// =========================================================

async function likeMovie(movie, button) {
    if (!currentUser) {
        alert("Please login first to like a movie.");
        openLogin();
        return;
    }

    const movieId = String(movie.movieId || movie.movie_id || "");

    try {
        const response = await fetch("/feedback", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                movie_id: movieId,
                movie_title: movie.title || "",
                poster: movie.poster || "",
                tmdb_rating: movie.tmdb_rating || "",
                overview: movie.overview || "",
                feedback: "like"
            })
        });

        if (response.ok && button) {
            button.classList.add("active");
            button.innerHTML = `<i class="bi bi-hand-thumbs-up-fill"></i> Liked`;
            const card = button.closest(".movie-card");
            if (card) {
                const dislikeBtn = card.querySelector(".dislike-button");
                if (dislikeBtn) {
                    dislikeBtn.classList.remove("active");
                    dislikeBtn.innerHTML = `<i class="bi bi-hand-thumbs-down-fill"></i> Dislike`;
                }
            }
        }
    } catch (e) {
        console.error("Like error:", e);
    }
}

async function dislikeMovie(movie, button) {
    if (!currentUser) {
        alert("Please login first to dislike a movie.");
        openLogin();
        return;
    }

    const movieId = String(movie.movieId || movie.movie_id || "");

    try {
        const response = await fetch("/feedback", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                movie_id: movieId,
                movie_title: movie.title || "",
                poster: movie.poster || "",
                tmdb_rating: movie.tmdb_rating || "",
                overview: movie.overview || "",
                feedback: "dislike"
            })
        });

        if (response.ok && button) {
            button.classList.add("active");
            button.innerHTML = `<i class="bi bi-hand-thumbs-down-fill"></i> Disliked`;
            const card = button.closest(".movie-card");
            if (card) {
                const likeBtn = card.querySelector(".like-button");
                if (likeBtn) {
                    likeBtn.classList.remove("active");
                    likeBtn.innerHTML = `<i class="bi bi-hand-thumbs-up-fill"></i> Like`;
                }
            }
        }
    } catch (e) {
        console.error("Dislike error:", e);
    }
}

async function openLikedMoviesSection() {
    document.getElementById("profile-menu")?.classList.remove("open");

    try {
        const response = await fetch("/feedback");
        const data = await response.json();
        let liked = (data.feedback || []).filter(m => m.feedback === "like");

        // Enrich with movie details
        liked = await Promise.all(
            liked.map(async movie => {
                try {
                    const detailRes = await fetch(`/movie-details/${encodeURIComponent(movie.movie_id)}`);
                    if (detailRes.ok) {
                        const details = await detailRes.json();
                        return { ...movie, ...details };
                    }
                } catch (e) {
                    console.warn(e);
                }
                return movie;
            })
        );

        showUserMovieList("Liked Movies", liked);

    } catch (e) {
        console.error(e);
        alert("Could not load Liked Movies.");
    }
}

async function openWatchlistSection() {
    document.getElementById("profile-menu")?.classList.remove("open");

    try {
        const response = await fetch("/watchlist");
        const data = await response.json();
        showUserMovieList("My Watchlist", data.watchlist || []);
    } catch (e) {
        console.error(e);
        alert("Could not load Watchlist.");
    }
}

function showUserMovieList(title, movies) {
    window.userMovieListCache = movies || [];
    document.getElementById("user-movie-list-popup")?.remove();

    const popup = document.createElement("div");
    popup.id = "user-movie-list-popup";

    popup.innerHTML = `
        <div class="user-movie-list-card">
            <button
                class="user-movie-list-close"
                onclick="document.getElementById('user-movie-list-popup')?.remove()"
            >×</button>
            <h2>${escapeHTML(title)}</h2>
            <div class="user-movie-list-items">
                ${
                    movies && movies.length > 0
                    ? movies.map((m, idx) => `
                        <div class="user-movie-item">
                            <div class="user-movie-poster-box">
                                ${m.poster ? `<img src="${escapeAttribute(m.poster)}" alt="${escapeAttribute(m.movie_title || m.title || "Movie")}">` : `<div class="user-movie-no-poster">🎬</div>`}
                            </div>
                            <div class="user-movie-info">
                                <strong>${escapeHTML(m.movie_title || m.title || "Movie")}</strong>
                                <button
                                    class="user-movie-details-button"
                                    onclick="openSavedMovieDetails(${idx})"
                                >
                                    View Movie Details
                                </button>
                            </div>
                        </div>
                    `).join("")
                    : `<p class="user-movie-empty">No movies saved yet.</p>`
                }
            </div>
        </div>
    `;

    document.body.appendChild(popup);
}

function openSavedMovieDetails(index) {
    const movie = (window.userMovieListCache || [])[index];
    if (!movie) return;

    document.getElementById("user-movie-list-popup")?.remove();
    openMovieModal(movie, "familiar");
}

async function loadPendingWatchReminder() {
    const shouldShow = sessionStorage.getItem("show_movie_feedback_after_watch");
    if (shouldShow !== "true" || !currentUser) return;

    try {
        const response = await fetch("/pending-watch");
        const data = await response.json();
        if (data && data.pending) {
            showMovieFeedbackPrompt(data.pending);
        }
    } catch (e) {
        console.warn("Pending watch error:", e);
    }
}

function showMovieFeedbackPrompt(movie) {
    if (document.getElementById("movie-feedback-prompt")) return;

    const overlay = document.createElement("div");
    overlay.id = "movie-feedback-prompt";
    overlay.className = "pending-watch-overlay";

    overlay.innerHTML = `
        <div class="pending-watch-card" role="dialog" aria-modal="true">
            <button
                type="button"
                class="pending-watch-close"
                onclick="dismissPendingWatch()"
                aria-label="Close"
            >×</button>
            <div class="pending-watch-content">
                ${movie.poster ? `<img src="${escapeAttribute(movie.poster)}" alt="${escapeAttribute(movie.movie_title || "Movie")}" class="pending-watch-poster">` : `<div class="pending-watch-poster-placeholder">🎬</div>`}
                <div class="pending-watch-info">
                    <div class="pending-watch-label">MOVIE FEEDBACK</div>
                    <h3 class="pending-watch-title">${escapeHTML(movie.movie_title || "Movie")}</h3>
                    <p class="pending-watch-prompt">Did you enjoy watching this movie?</p>
                    <div class="pending-watch-actions">
                        <button type="button" class="pending-watch-button like-button" id="pending-like-btn">
                            <i class="bi bi-hand-thumbs-up-fill"></i> Yes, liked it
                        </button>
                        <button type="button" class="pending-watch-button dislike-button" id="pending-dislike-btn">
                            <i class="bi bi-hand-thumbs-down-fill"></i> Not for me
                        </button>
                    </div>
                </div>
            </div>
        </div>
    `;

    document.body.appendChild(overlay);

    overlay.querySelector("#pending-like-btn")?.addEventListener("click", async function () {
        await likeMovie(movie);
        dismissPendingWatch();
    });

    overlay.querySelector("#pending-dislike-btn")?.addEventListener("click", async function () {
        await dislikeMovie(movie);
        dismissPendingWatch();
    });
}

async function dismissPendingWatch() {
    sessionStorage.removeItem("show_movie_feedback_after_watch");
    document.getElementById("movie-feedback-prompt")?.remove();
    try {
        await fetch("/pending-watch/dismiss", { method: "POST" });
    } catch (e) {
        console.error(e);
    }
}

// =========================================================
// ESCAPE HELPERS
// =========================================================

function escapeHTML(str) {
    if (str === null || str === undefined) return "";
    return String(str)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}

function escapeAttribute(str) {
    if (str === null || str === undefined) return "";
    return String(str)
        .replace(/&/g, "&amp;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
}


// =========================================================
// PART 5: STICKY-NOTE NOTEBOOK ONBOARDING LOGIC
// =========================================================

let onboardingStep = 1;
const ONBOARDING_TOTAL_STEPS = 5;
const ONBOARDING_GENRE_LIMIT = 3;

let onboardingData = {
    genres: [],
    languages: [],
    favourite_movies: [],
    ott_platforms: [],
    moods: []
};

let onboardingSearchTimer = null;

async function startOnboarding(isEditing = false) {
    if (!currentUser) {
        openLogin();
        return;
    }

    onboardingStep = 1;

    if (isEditing) {
        try {
            const res = await fetch("/preferences");
            if (res.ok) {
                const data = await res.json();
                if (data.success && data.preferences) {
                    onboardingData = {
                        genres: data.preferences.genres || [],
                        languages: data.preferences.languages || [],
                        favourite_movies: data.preferences.favourite_movies || [],
                        ott_platforms: data.preferences.ott_platforms || [],
                        moods: data.preferences.moods || []
                    };
                }
            }
        } catch (e) {
            console.warn("Could not prefill onboarding data:", e);
        }
    } else {
        onboardingData = {
            genres: [],
            languages: [],
            favourite_movies: [],
            ott_platforms: [],
            moods: []
        };
    }

    const modal = document.getElementById("onboarding-modal");
    if (modal) {
        modal.style.display = "flex";
        populateOnboardingUI();
        renderOnboardingStep(1);
    }
}

function dismissOnboarding() {
    const modal = document.getElementById("onboarding-modal");
    if (modal) modal.style.display = "none";
}

function populateOnboardingUI() {
    // 1. Genres
    document.querySelectorAll("#onboarding-genres-grid .sticky-pill").forEach(btn => {
        const g = btn.dataset.genre;
        if (onboardingData.genres.includes(g)) {
            btn.classList.add("selected");
        } else {
            btn.classList.remove("selected");
        }
    });

    // 2. Languages
    document.querySelectorAll("#onboarding-languages-grid .sticky-lang-card").forEach(btn => {
        const l = btn.dataset.lang;
        if (onboardingData.languages.includes(l)) {
            btn.classList.add("selected");
        } else {
            btn.classList.remove("selected");
        }
    });

    // 3. Movies
    renderSelectedOnboardingMovies();

    // 4. OTT
    document.querySelectorAll("#onboarding-ott-grid .sticky-ott-item").forEach(btn => {
        const o = btn.dataset.ott;
        if (onboardingData.ott_platforms.includes(o)) {
            btn.classList.add("selected");
        } else {
            btn.classList.remove("selected");
        }
    });

    // 5. Moods
    document.querySelectorAll("#onboarding-moods-grid .sticky-mood-item").forEach(btn => {
        const m = btn.dataset.mood;
        if (onboardingData.moods.includes(m)) {
            btn.classList.add("selected");
        } else {
            btn.classList.remove("selected");
        }
    });
}

function renderOnboardingStep(stepNumber, direction = "next") {
    const pageCard = document.getElementById("sticky-notebook-page");
    if (!pageCard) return;

    pageCard.classList.remove("flip-next", "flip-prev");
    pageCard.classList.add(direction === "next" ? "flip-next" : "flip-prev");

    setTimeout(() => {
        onboardingStep = stepNumber;

        const badge = document.getElementById("sticky-step-badge");
        if (badge) badge.textContent = `${onboardingStep}/${ONBOARDING_TOTAL_STEPS}`;

        for (let i = 1; i <= ONBOARDING_TOTAL_STEPS; i++) {
            const pane = document.getElementById(`onboarding-q-${i}`);
            if (pane) {
                if (i === onboardingStep) {
                    pane.style.display = "block";
                    pane.classList.add("active");
                } else {
                    pane.style.display = "none";
                    pane.classList.remove("active");
                }
            }
        }

        const backBtn = document.getElementById("onboarding-back-btn");
        const nextBtn = document.getElementById("onboarding-next-btn");
        const skipBtn = document.getElementById("onboarding-skip-btn");

        if (backBtn) {
            backBtn.style.visibility = onboardingStep > 1 ? "visible" : "hidden";
        }

        // STRICT REQUIREMENT: Skip button is ALWAYS visible on ALL 5 questions!
        if (skipBtn) {
            skipBtn.style.visibility = "visible";
            skipBtn.style.display = "inline-flex";
        }

        if (nextBtn) {
            if (onboardingStep === ONBOARDING_TOTAL_STEPS) {
                nextBtn.innerHTML = `Finish <i class="bi bi-check-lg"></i>`;
            } else {
                nextBtn.innerHTML = `Next <i class="bi bi-arrow-right"></i>`;
            }
        }

        pageCard.classList.remove("flip-next", "flip-prev");
    }, 220);
}

function toggleOnboardingGenre(btn) {
    const genre = btn.dataset.genre;
    if (btn.classList.contains("selected")) {
        btn.classList.remove("selected");
        onboardingData.genres = onboardingData.genres.filter(g => g !== genre);
    } else {
        if (onboardingData.genres.length >= ONBOARDING_GENRE_LIMIT) {
            alert(`You can select up to ${ONBOARDING_GENRE_LIMIT} genres.`);
            return;
        }
        btn.classList.add("selected");
        if (!onboardingData.genres.includes(genre)) {
            onboardingData.genres.push(genre);
        }
    }
}

function toggleOnboardingLanguage(btn) {
    const lang = btn.dataset.lang;
    btn.classList.toggle("selected");
    if (btn.classList.contains("selected")) {
        if (!onboardingData.languages.includes(lang)) {
            onboardingData.languages.push(lang);
        }
    } else {
        onboardingData.languages = onboardingData.languages.filter(l => l !== lang);
    }
}

function onOnboardingSearchInput(query) {
    clearTimeout(onboardingSearchTimer);
    const dropdown = document.getElementById("onboarding-search-dropdown");
    const loader = document.getElementById("onboarding-search-loader");

    if (!query || query.trim().length < 2) {
        if (dropdown) dropdown.style.display = "none";
        if (loader) loader.style.display = "none";
        return;
    }

    if (loader) loader.style.display = "inline-block";

    onboardingSearchTimer = setTimeout(async () => {
        try {
            const res = await fetch(`/search?q=${encodeURIComponent(query.trim())}&limit=8`);
            const data = await res.json();
            if (loader) loader.style.display = "none";

            if (data.success && data.movies && data.movies.length > 0) {
                dropdown.innerHTML = data.movies.map(m => {
                    const posterUrl = m.poster || m.poster_url || "https://via.placeholder.com/60x90/2b1d19/fbf5e6?text=Movie";
                    const safeMovieObj = JSON.stringify({
                        movieId: m.movieId || m.movie_id,
                        title: m.title,
                        poster: posterUrl
                    }).replace(/"/g, "&quot;");

                    return `
                        <div class="sticky-search-item" onclick="addOnboardingMovie(JSON.parse('${safeMovieObj.replace(/'/g, "\\'")}'))">
                            <img class="search-thumb" src="${posterUrl}" alt="${m.title}" onerror="this.src='https://via.placeholder.com/60x90/2b1d19/fbf5e6?text=Movie'">
                            <div class="search-info">
                                <strong>${m.title}</strong>
                                <small>${m.genres || "Movie"}</small>
                            </div>
                        </div>
                    `;
                }).join("");
                dropdown.style.display = "block";
            } else {
                dropdown.innerHTML = `<div style="padding:10px; font-size:12px; color:#666; text-align:center;">No matching movies found</div>`;
                dropdown.style.display = "block";
            }
        } catch (e) {
            console.warn(e);
            if (loader) loader.style.display = "none";
        }
    }, 300);
}

function addOnboardingMovie(movie) {
    const id = String(movie.movieId);
    const exists = onboardingData.favourite_movies.some(m => String(m.movieId) === id);
    if (!exists) {
        onboardingData.favourite_movies.push(movie);
        renderSelectedOnboardingMovies();
    }
    const dropdown = document.getElementById("onboarding-search-dropdown");
    if (dropdown) dropdown.style.display = "none";
    const input = document.getElementById("onboarding-movie-search-input");
    if (input) input.value = "";
}

function removeOnboardingMovie(movieId) {
    onboardingData.favourite_movies = onboardingData.favourite_movies.filter(m => String(m.movieId) !== String(movieId));
    renderSelectedOnboardingMovies();
}

function renderSelectedOnboardingMovies() {
    const container = document.getElementById("onboarding-selected-movies-list");
    if (!container) return;

    if (!onboardingData.favourite_movies || onboardingData.favourite_movies.length === 0) {
        container.innerHTML = `<span class="sticky-empty-note">No movies picked yet. Type above to add titles!</span>`;
        return;
    }

    container.innerHTML = onboardingData.favourite_movies.map(m => `
        <span class="sticky-movie-chip">
            <span>${m.title}</span>
            <button type="button" class="chip-remove" onclick="removeOnboardingMovie('${m.movieId}')" title="Remove">×</button>
        </span>
    `).join("");
}

function toggleOnboardingOtt(btn) {
    const ott = btn.dataset.ott;
    btn.classList.toggle("selected");
    if (btn.classList.contains("selected")) {
        if (!onboardingData.ott_platforms.includes(ott)) {
            onboardingData.ott_platforms.push(ott);
        }
    } else {
        onboardingData.ott_platforms = onboardingData.ott_platforms.filter(o => o !== ott);
    }
}

function toggleOnboardingMood(btn) {
    const mood = btn.dataset.mood;
    btn.classList.toggle("selected");
    if (btn.classList.contains("selected")) {
        if (!onboardingData.moods.includes(mood)) {
            onboardingData.moods.push(mood);
        }
    } else {
        onboardingData.moods = onboardingData.moods.filter(m => m !== mood);
    }
}

function prevOnboardingStep() {
    if (onboardingStep > 1) {
        renderOnboardingStep(onboardingStep - 1, "prev");
    }
}

function skipOnboardingStep() {
    if (onboardingStep < ONBOARDING_TOTAL_STEPS) {
        renderOnboardingStep(onboardingStep + 1, "next");
    } else {
        submitOnboardingPreferences();
    }
}

function nextOnboardingStep() {
    if (onboardingStep < ONBOARDING_TOTAL_STEPS) {
        renderOnboardingStep(onboardingStep + 1, "next");
    } else {
        submitOnboardingPreferences();
    }
}

let isSubmittingOnboarding = false;
async function submitOnboardingPreferences() {
    if (isSubmittingOnboarding) return;
    isSubmittingOnboarding = true;

    try {
        const payload = {
            genres: onboardingData.genres || [],
            languages: onboardingData.languages || [],
            favourite_movies: onboardingData.favourite_movies || [],
            ott_platforms: onboardingData.ott_platforms || [],
            moods: onboardingData.moods || [],
            onboarding_completed: true
        };

        const res = await fetch("/preferences", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });

        const data = await res.json();
        if (data.success) {
            if (currentUser) {
                currentUser.onboarding_completed = true;
            }
            dismissOnboarding();
            alert("🎉 Your movie taste is all set up! Redirecting to your personalized recommendations.");
            loadOttProviderShelves();
            goHome();
            if (payload.genres && payload.genres.length > 0) {
                showFamiliar();
            }
        } else {
            alert(data.error || "Could not save preferences.");
        }
    } catch (e) {
        console.error(e);
        alert("Failed to save taste preferences.");
    } finally {
        isSubmittingOnboarding = false;
    }
}


// =========================================================

// WATCHLIST, LIKED MOVIES & PROFILE CONTROLLERS
// =========================================================

async function loadWatchlist() {
    const container = document.getElementById("watchlist-results");
    const emptyState = document.getElementById("watchlist-empty-state");
    const countBadge = document.getElementById("watchlist-count-badge");
    if (!container) return;

    container.innerHTML = `<div class="loading"><div class="spinner"></div><p>Loading your saved watchlist...</p></div>`;
    if (emptyState) emptyState.style.display = "none";

    try {
        const res = await fetch("/watchlist");
        const data = await res.json();

        if (data.success && data.watchlist) {
            window.currentWatchlistCache = data.watchlist;
            if (countBadge) countBadge.textContent = `${data.watchlist.length} Movies`;

            if (data.watchlist.length === 0) {
                container.innerHTML = "";
                if (emptyState) emptyState.style.display = "block";
            } else {
                renderMovieCards(data.watchlist, container, "watchlist");
            }
        } else {
            container.innerHTML = `<p class="error">Could not load watchlist.</p>`;
        }
    } catch (e) {
        console.error(e);
        container.innerHTML = `<p class="error">Failed to load watchlist.</p>`;
    }
}

function filterWatchlist(platform) {
    const container = document.getElementById("watchlist-results");
    const emptyState = document.getElementById("watchlist-empty-state");
    if (!container || !window.currentWatchlistCache) return;

    let movies = window.currentWatchlistCache;
    if (platform && platform.toLowerCase() !== "all") {
        movies = movies.filter(m => {
            const providers = m.streaming_providers || [];
            return providers.some(p => {
                const name = (p.name || p || "").toLowerCase();
                return name.includes(platform.toLowerCase());
            });
        });
    }

    if (movies.length === 0) {
        container.innerHTML = "";
        if (emptyState) emptyState.style.display = "block";
    } else {
        if (emptyState) emptyState.style.display = "none";
        renderMovieCards(movies, container, "watchlist");
    }
}

async function loadLikedMovies() {
    const container = document.getElementById("liked-results");
    const emptyState = document.getElementById("liked-empty-state");
    const countBadge = document.getElementById("liked-count-badge");
    if (!container) return;

    container.innerHTML = `<div class="loading"><div class="spinner"></div><p>Loading your liked movies...</p></div>`;
    if (emptyState) emptyState.style.display = "none";

    try {
        const res = await fetch("/feedback");
        const data = await res.json();

        if (data.logged_in && data.feedback) {
            const liked = data.feedback.filter(m => m.feedback === "like");
            window.currentLikedCache = liked;
            if (countBadge) countBadge.textContent = `${liked.length} Movies`;

            if (liked.length === 0) {
                container.innerHTML = "";
                if (emptyState) emptyState.style.display = "block";
            } else {
                renderMovieCards(liked, container, "liked");
            }
        } else {
            container.innerHTML = `<p class="error">Could not load liked movies.</p>`;
        }
    } catch (e) {
        console.error(e);
        container.innerHTML = `<p class="error">Failed to load liked movies.</p>`;
    }
}

async function loadProfileData() {
    if (!currentUser) return;

    const nameEl = document.getElementById("profile-section-name");
    const emailEl = document.getElementById("profile-section-email");
    const avatarEl = document.getElementById("profile-section-avatar");

    if (nameEl) nameEl.textContent = currentUser.name || "User";
    if (emailEl) emailEl.textContent = currentUser.email || "";
    if (avatarEl) avatarEl.textContent = (currentUser.name ? currentUser.name[0] : "U").toUpperCase();

    try {
        const prefRes = await fetch("/preferences");
        if (prefRes.ok) {
            const prefData = await prefRes.json();
            if (prefData.success && prefData.preferences) {
                const p = prefData.preferences;

                const genresEl = document.getElementById("profile-genres-list");
                if (genresEl) {
                    if (p.genres && p.genres.length > 0) {
                        genresEl.innerHTML = p.genres.map(g => `<span class="taste-pill-tag">${g}</span>`).join("");
                    } else {
                        genresEl.innerHTML = `<span class="taste-empty-text">None set yet. Click Update Movie Taste to configure.</span>`;
                    }
                }

                const langEl = document.getElementById("profile-languages-list");
                if (langEl) {
                    if (p.languages && p.languages.length > 0) {
                        langEl.innerHTML = p.languages.map(l => `<span class="taste-pill-tag">${l === 'Hindi' ? '🇮🇳' : '🌐'} ${l}</span>`).join("");
                    } else {
                        langEl.innerHTML = `<span class="taste-empty-text">Hindi & English (Default)</span>`;
                    }
                }

                const moviesEl = document.getElementById("profile-movies-list");
                if (moviesEl) {
                    if (p.favourite_movies && p.favourite_movies.length > 0) {
                        moviesEl.innerHTML = p.favourite_movies.map(m => `<span class="taste-movie-chip">🎬 ${m.title || m}</span>`).join("");
                    } else {
                        moviesEl.innerHTML = `<span class="taste-empty-text">None picked yet.</span>`;
                    }
                }

                const ottEl = document.getElementById("profile-ott-list");
                if (ottEl) {
                    if (p.ott_platforms && p.ott_platforms.length > 0) {
                        ottEl.innerHTML = p.ott_platforms.map(o => `<span class="taste-pill-tag"><i class="bi bi-tv"></i> ${o}</span>`).join("");
                    } else {
                        ottEl.innerHTML = `<span class="taste-empty-text">All streaming platforms</span>`;
                    }
                }

                const moodsEl = document.getElementById("profile-moods-list");
                if (moodsEl) {
                    if (p.moods && p.moods.length > 0) {
                        moodsEl.innerHTML = p.moods.map(m => `<span class="taste-pill-tag">${m}</span>`).join("");
                    } else {
                        moodsEl.innerHTML = `<span class="taste-empty-text">A mix of everything</span>`;
                    }
                }

                const genreStat = document.getElementById("insight-genres-count");
                if (genreStat) genreStat.textContent = p.genres ? p.genres.length : 0;

                const platformStat = document.getElementById("insight-platforms-count");
                if (platformStat) platformStat.textContent = p.ott_platforms ? p.ott_platforms.length : 0;
            }
        }

        const fbRes = await fetch("/feedback");
        if (fbRes.ok) {
            const fbData = await fbRes.json();
            const liked = (fbData.feedback || []).filter(m => m.feedback === "like");
            const likedStat = document.getElementById("insight-liked-count");
            if (likedStat) likedStat.textContent = liked.length;
            renderAffinityBars(liked);
        }

        const wlRes = await fetch("/watchlist");
        if (wlRes.ok) {
            const wlData = await wlRes.json();
            const wlCount = (wlData.watchlist || []).length;
            const wlStat = document.getElementById("insight-watchlist-count");
            if (wlStat) wlStat.textContent = wlCount;
        }

    } catch (e) {
        console.warn("Could not load full profile data:", e);
    }
}

function renderAffinityBars(likedMovies) {
    const container = document.getElementById("insights-affinity-bars");
    if (!container) return;

    if (!likedMovies || likedMovies.length === 0) {
        container.innerHTML = `<p class="taste-empty-text">Like a few movies while browsing to see your personalized genre affinity distribution.</p>`;
        return;
    }

    const genreCounts = {};
    likedMovies.forEach(m => {
        const gList = (m.genres || "Drama").split("|");
        gList.forEach(g => {
            if (g && g !== "(no genres listed)") {
                genreCounts[g] = (genreCounts[g] || 0) + 1;
            }
        });
    });

    const entries = Object.entries(genreCounts).sort((a, b) => b[1] - a[1]).slice(0, 5);
    const maxVal = entries[0] ? entries[0][1] : 1;

    container.innerHTML = entries.map(([genre, count]) => {
        const pct = Math.round((count / maxVal) * 100);
        return `
            <div class="affinity-bar-row">
                <div class="affinity-bar-label">
                    <span>${genre}</span>
                    <span>${count} liked</span>
                </div>
                <div class="affinity-bar-track">
                    <div class="affinity-bar-fill" style="width: ${pct}%;"></div>
                </div>
            </div>
        `;
    }).join("");
}


// =============================================================
// MASTER SPECIFICATION: OTT HOMEPAGE, CAROUSELS, PROVIDER CATALOGUE,
// DISCOVER VIBE/GENRE, AND PARTY MODE IMPLEMENTATION
// =============================================================

let currentTrendingMovie = null;
let currentCatalogueProvider = 'Netflix';
let currentCatalogueYearRange = 'all';
let currentCataloguePage = 1;
let currentCatalogueMovies = [];
let partyPollInterval = null;
let currentActivePartyCode = null;
let partySelectedMovieData = null;

// --- 2.2 TRENDING FEATURE BANNER ---
async function loadTrendingBanner() {
    const titleEl = document.getElementById("trending-title");
    if (!titleEl) return;

    try {
        const res = await fetch("/trending-banner");
        const data = await res.json();
        if (data.success && data.movie) {
            currentTrendingMovie = data.movie;
            titleEl.textContent = data.movie.title;
            const yearEl = document.getElementById("trending-year");
            const ratingEl = document.getElementById("trending-rating");
            const provEl = document.getElementById("trending-provider");
            const overviewEl = document.getElementById("trending-overview");
            const backdropEl = document.getElementById("trending-backdrop");
            const watchBtn = document.getElementById("trending-watch-now");

            if (yearEl) yearEl.textContent = data.movie.release_year || "2024";
            if (ratingEl) ratingEl.innerHTML = `<i class="bi bi-star-fill"></i> ${data.movie.tmdb_rating || "8.2"}`;
            if (provEl) provEl.textContent = data.movie.provider || "JioHotstar";
            if (overviewEl) overviewEl.textContent = data.movie.overview || "Trending across Indian OTT streaming platforms.";
            if (backdropEl && data.movie.backdrop) {
                backdropEl.style.backgroundImage = `url('${data.movie.backdrop}')`;
            }
            const badgeEl = document.getElementById("trending-badge");
            if (badgeEl && data.movie.label) {
                badgeEl.innerHTML = `<i class="bi bi-fire"></i> ${escapeHTML(data.movie.label)}`;
            }
            if (watchBtn) {
                if (data.movie.watch_now_url) {
                    watchBtn.href = data.movie.watch_now_url;
                    watchBtn.style.display = "inline-flex";
                } else {
                    watchBtn.style.display = "none";
                }
            }
        }
    } catch (e) {
        console.error("Failed to load trending banner:", e);
    }
}

function openTrendingDetails() {
    if (currentTrendingMovie) {
        openMovieModal(currentTrendingMovie, currentTrendingMovie.provider);
    }
}

// --- 2.4 OTT PROVIDER ROWS & CAROUSELS ---
async function loadOttProviderShelves() {
    const container = document.getElementById("ott-provider-shelves");
    if (!container) return;

    try {
        const res = await fetch("/provider-shelves");
        const data = await res.json();
        if (data.success && Array.isArray(data.shelves)) {
            container.innerHTML = "";
            data.shelves.forEach(shelf => {
                const rowEl = document.createElement("div");
                rowEl.className = "ott-shelf-row";
                rowEl.id = `shelf-row-${shelf.provider_id}`;

                let cardsHtml = "";
                shelf.movies.forEach(movie => {
                    const poster = movie.poster && movie.poster !== "None" ? movie.poster : "https://via.placeholder.com/300x450/231224/f3e5ab?text=Poster";
                    const rating = movie.tmdb_rating && movie.tmdb_rating !== "N/A" ? `<span class="ott-card-rating"><i class="bi bi-star-fill"></i> ${movie.tmdb_rating}</span>` : "";
                    const titleEscaped = escapeHTML(movie.title || "Movie");
                    const movieJson = escapeHTML(JSON.stringify(movie));

                    cardsHtml += `
                        <div class="ott-shelf-card" onclick='openMovieModal(${movieJson}, "${shelf.name}")' title="${titleEscaped}">
                            <div class="ott-card-poster-wrap">
                                <img class="ott-card-poster" src="${poster}" alt="${titleEscaped}" loading="lazy">
                                ${rating}
                            </div>
                            <div class="ott-card-body">
                                <h4 class="ott-card-title">${titleEscaped}</h4>
                                <span class="ott-card-year">${movie.release_year || ""}</span>
                            </div>
                        </div>
                    `;
                });

                // End of row: View All card
                const viewAllCard = `
                    <div class="carousel-view-all-card" onclick="openProviderCatalogue('${shelf.name}')">
                        <div class="view-all-icon"><i class="bi bi-arrow-right-circle-fill"></i></div>
                        <span>View All ${shelf.name} →</span>
                    </div>
                `;

                rowEl.innerHTML = `
                    <div class="ott-shelf-header">
                        <div class="ott-shelf-title-wrap">
                            <img class="ott-shelf-logo" src="${shelf.logo}" alt="${shelf.name}">
                            <h3 class="ott-shelf-name">${shelf.name}</h3>
                        </div>
                        <button type="button" class="ott-shelf-view-all-link" onclick="openProviderCatalogue('${shelf.name}')">
                            View All <i class="bi bi-arrow-right"></i>
                        </button>
                    </div>
                    <div class="ott-shelf-carousel-wrap">
                        <button type="button" class="carousel-arrow prev" onclick="scrollShelf('${shelf.provider_id}', -1)" aria-label="Previous">
                            <i class="bi bi-chevron-left"></i>
                        </button>
                        <div class="ott-shelf-track" id="shelf-track-${shelf.provider_id}">
                            ${cardsHtml}
                            ${viewAllCard}
                        </div>
                        <button type="button" class="carousel-arrow next" onclick="scrollShelf('${shelf.provider_id}', 1)" aria-label="Next">
                            <i class="bi bi-chevron-right"></i>
                        </button>
                    </div>
                `;

                container.appendChild(rowEl);
            });
        }
    } catch (e) {
        console.error("Failed to load OTT provider shelves:", e);
    }
}

function scrollShelf(providerId, direction) {
    const track = document.getElementById(`shelf-track-${providerId}`);
    if (!track) return;
    const scrollAmount = Math.max(300, track.clientWidth * 0.75) * direction;
    track.scrollBy({ left: scrollAmount, behavior: "smooth" });
}

// --- PART 3: PROVIDER CATALOGUE SECTION ---
async function openProviderCatalogue(providerName) {
    currentCatalogueProvider = providerName;
    currentCatalogueYearRange = "all";
    currentCataloguePage = 1;
    currentCatalogueMovies = [];

    // Update section UI
    showSection("provider-catalogue-section");

    const nameEl = document.getElementById("provider-catalogue-name");
    const countEl = document.getElementById("provider-catalogue-count");
    if (nameEl) nameEl.textContent = `${providerName} Movies`;
    if (countEl) countEl.textContent = "Loading...";

    // Reset year filter dropdown
    const yearSelect = document.getElementById("provider-year-select");
    if (yearSelect) yearSelect.value = "all";

    await fetchProviderCatalogue(providerName, "all", 1, false);
}

async function setProviderYearFilter(yearRange) {
    currentCatalogueYearRange = yearRange;
    currentCataloguePage = 1;

    // Sync dropdown value if triggered programmatically
    const yearSelect = document.getElementById("provider-year-select");
    if (yearSelect && yearSelect.value !== yearRange) {
        yearSelect.value = yearRange;
    }

    await fetchProviderCatalogue(currentCatalogueProvider, yearRange, 1, false);
}

async function fetchProviderCatalogue(providerName, yearRange, page, append = false) {
    const grid = document.getElementById("provider-catalogue-grid");
    const emptyState = document.getElementById("provider-catalogue-empty");
    const loadMoreWrap = document.getElementById("provider-catalogue-pagination");
    const countEl = document.getElementById("provider-catalogue-count");
    if (!grid) return;

    if (!append) {
        grid.innerHTML = '<div class="spinner-wrap"><div class="spinner"></div><p>Loading catalogue...</p></div>';
    }

    try {
        const res = await fetch(`/provider/${encodeURIComponent(providerName)}/movies?year_range=${yearRange}&page=${page}&limit=24`);
        const data = await res.json();

        if (data.success) {
            if (countEl) {
                countEl.textContent = `${data.total_count} Title${data.total_count === 1 ? '' : 's'}`;
            }

            if (!append) {
                currentCatalogueMovies = data.movies || [];
                grid.innerHTML = "";
            } else {
                currentCatalogueMovies = currentCatalogueMovies.concat(data.movies || []);
            }

            if (currentCatalogueMovies.length === 0) {
                if (emptyState) emptyState.style.display = "block";
                if (loadMoreWrap) loadMoreWrap.style.display = "none";
                return;
            }

            if (emptyState) emptyState.style.display = "none";

            // Render cards with dedicated scoped classes and 2:3 aspect-ratio wrappers
            data.movies.forEach(movie => {
                const poster = movie.poster && movie.poster !== "None" ? movie.poster : "https://via.placeholder.com/300x450/231224/f3e5ab?text=Poster";
                const rating = movie.tmdb_rating && movie.tmdb_rating !== "N/A" ? `<span class="rating-badge"><i class="bi bi-star-fill"></i> ${movie.tmdb_rating}</span>` : "";
                const titleEscaped = escapeHTML(movie.title || "Movie");

                const card = document.createElement("div");
                card.className = "movie-card provider-catalogue-card";
                card.onclick = () => openMovieModal(movie, providerName);
                card.innerHTML = `
                    <div class="movie-poster-wrapper provider-catalogue-poster-wrap">
                        <img class="movie-poster provider-catalogue-poster" src="${poster}" alt="${titleEscaped}" loading="lazy" onerror="this.onerror=null;this.src='https://via.placeholder.com/300x450/231224/f3e5ab?text=No+Poster';">
                        ${rating}
                    </div>
                    <div class="movie-info provider-catalogue-card-info">
                        <h4 class="movie-title" title="${titleEscaped}">${titleEscaped}</h4>
                        <div class="movie-meta-row">
                            <span class="movie-year">${movie.release_year || ""}</span>
                            <span class="movie-provider-tag">${escapeHTML(providerName)}</span>
                        </div>
                    </div>
                `;
                grid.appendChild(card);
            });

            // Pagination load more
            if (loadMoreWrap) {
                if (page < data.total_pages) {
                    loadMoreWrap.style.display = "flex";
                } else {
                    loadMoreWrap.style.display = "none";
                }
            }
        }
    } catch (e) {
        console.error("Failed to fetch provider catalogue:", e);
        if (!append) {
            grid.innerHTML = '<p class="error-msg">Failed to load movies. Please try again.</p>';
        }
    }
}

function loadMoreProviderMovies() {
    currentCataloguePage += 1;
    fetchProviderCatalogue(currentCatalogueProvider, currentCatalogueYearRange, currentCataloguePage, true);
}

// --- PART 4: MOVIE DETAILS WATCH NOW URL RESOLUTION ---
async function setupWatchNowButton(movie, providerContext) {
    const watchBtn = document.getElementById("movie-detail-watch-now");
    const unavailBadge = document.getElementById("movie-detail-watch-unavailable");
    if (!watchBtn) return;

    let targetUrl = movie.watch_now_url || null;

    if (!targetUrl && movie.movie_id) {
        try {
            const urlQuery = providerContext ? `?provider=${encodeURIComponent(providerContext)}` : "";
            const res = await fetch(`/watch-url/${movie.movie_id}${urlQuery}`);
            const data = await res.json();
            if (data.success && data.watch_now_url) {
                targetUrl = data.watch_now_url;
            }
        } catch (e) {
            console.error("Failed to resolve watch-now URL:", e);
        }
    }

    if (targetUrl) {
        watchBtn.href = targetUrl;
        watchBtn.style.display = "inline-flex";
        if (unavailBadge) unavailBadge.style.display = "none";
    } else {
        watchBtn.style.display = "none";
        if (unavailBadge) unavailBadge.style.display = "inline-flex";
    }
}

// --- PART 5: DISCOVER PAGE VERTICAL GENRES & VIBE ---
function updateVerticalGenreCount() {
    const checked = document.querySelectorAll('input[name="discover_genre"]:checked');
    const badge = document.getElementById("vertical-genre-selected-count");
    if (badge) {
        badge.textContent = `${checked.length} selected`;
    }
}

async function discoverByVerticalGenres() {
    const checked = document.querySelectorAll('input[name="discover_genre"]:checked');
    const genres = Array.from(checked).map(c => c.value);

    if (genres.length === 0) {
        alert("Please select at least one genre to discover movies.");
        return;
    }

    const submitBtn = document.querySelector(".discover-genre-submit-btn");
    if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.classList.add("disabled");
    }

    const inputContainer = document.getElementById("discover-input-container");
    const resultsContainer = document.getElementById("discover-results-container");
    const resultsTitle = document.getElementById("discover-results-title");
    const resultsGrid = document.getElementById("discover-results");

    if (inputContainer) inputContainer.style.display = "none";
    if (resultsContainer) resultsContainer.style.display = "block";
    if (resultsTitle) resultsTitle.textContent = `Discover: ${genres.join(", ")}`;
    if (resultsGrid) resultsGrid.innerHTML = '<div class="spinner-wrap"><div class="spinner"></div><p>Finding movies matching your genres...</p></div>';

    try {
        const res = await fetch("/recommend", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ genres: genres, mode: "discover", top_n: 30 })
        });
        if (!res.ok) {
            throw new Error(`Server returned HTTP ${res.status}`);
        }
        const data = await res.json();
        if (data.success && resultsGrid) {
            window.discoverFullResults = data.recommendations || [];
            renderMovieCards(data.recommendations || [], resultsGrid, "discover");
        } else {
            if (resultsGrid) {
                resultsGrid.innerHTML = '<div class="no-results"><h3>No recommendations found.</h3><p>' + escapeHTML(data.error || 'Please try selecting different genres.') + '</p></div>';
            }
        }
    } catch (e) {
        console.error("Genre discover error:", e);
        if (resultsGrid) {
            resultsGrid.innerHTML = '<div class="no-results"><p class="error-msg">Error generating recommendations. Please check your connection and try again.</p></div>';
        }
    } finally {
        if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.classList.remove("disabled");
        }
    }
}

function returnToDiscoverSearch() {
    const inputContainer = document.getElementById("discover-input-container");
    const resultsContainer = document.getElementById("discover-results-container");
    if (inputContainer) inputContainer.style.display = "block";
    if (resultsContainer) resultsContainer.style.display = "none";
}

// --- PART 7: PARTY MODE FLOWS & REAL-TIME POLLING ---
function openCreatePartyStep1() {
    closePartyModals();
    partySelectedMovieData = null;
    window.partyDraftName = null;
    window.partyDraftHost = null;

    const nameInput = document.getElementById("party-name-input");
    if (nameInput) nameInput.value = "";

    const searchInput = document.getElementById("party-movie-search-input");
    if (searchInput) searchInput.value = "";

    const resultsEl = document.getElementById("party-movie-search-results");
    if (resultsEl) resultsEl.innerHTML = '<p class="note">Type a movie title to search (e.g. Inception, Dark Knight)...</p>';

    const preview = document.getElementById("party-selected-preview");
    if (preview) preview.style.display = "none";

    const previewImg = document.getElementById("party-selected-poster");
    if (previewImg) previewImg.src = "";

    const previewTitle = document.getElementById("party-selected-title");
    if (previewTitle) previewTitle.textContent = "";

    const previewYear = document.getElementById("party-selected-year");
    if (previewYear) previewYear.textContent = "";

    const finishBtn = document.getElementById("party-create-finish-btn");
    if (finishBtn) finishBtn.disabled = true;

    const modal = document.getElementById("party-create-step1-modal");
    if (modal) {
        modal.style.display = "flex";
    }
}

function goToPartyStep2(event) {
    if (event) event.preventDefault();
    const nameInput = document.getElementById("party-name-input");
    const partyName = (nameInput ? nameInput.value : "").trim();

    if (!partyName) {
        alert("Please enter a party name.");
        return;
    }

    window.partyDraftName = partyName;
    window.partyDraftHost = (currentUser && currentUser.name) ? currentUser.name : "Host";

    closePartyModals();
    const modal2 = document.getElementById("party-create-step2-modal");
    if (modal2) {
        modal2.style.display = "flex";
        // Clean search input, no auto query
        const searchInput = document.getElementById("party-movie-search-input");
        if (searchInput) searchInput.value = "";
        const resultsEl = document.getElementById("party-movie-search-results");
        if (resultsEl) resultsEl.innerHTML = '<p class="note">Type a movie title to search (e.g. Inception, Dark Knight)...</p>';
    }
}

let partySearchTimeout = null;
let partySearchRequestId = 0;
let partySearchAbortController = null;

function searchPartyMovies(query) {
    clearTimeout(partySearchTimeout);

    if (partySearchAbortController) {
        partySearchAbortController.abort();
        partySearchAbortController = null;
    }

    const currentReqId = ++partySearchRequestId;
    const q = (query || "").trim();
    const resultsEl = document.getElementById("party-movie-search-results");
    if (!resultsEl) return;

    if (!q) {
        resultsEl.innerHTML = '<p class="note">Type a movie title to search...</p>';
        return;
    }

    // Immediately clear outdated results and show loading indicator
    resultsEl.innerHTML = '<div class="spinner-wrap" style="padding:15px;"><div class="spinner" style="width:24px;height:24px;"></div><p style="font-size:0.85rem;margin-top:6px;color:#c9b9c9;">Searching movies...</p></div>';

    partySearchTimeout = setTimeout(async () => {
        if (currentReqId !== partySearchRequestId) return;

        partySearchAbortController = new AbortController();

        try {
            const res = await fetch(`/search?query=${encodeURIComponent(q)}`, {
                signal: partySearchAbortController.signal
            });
            if (!res.ok) throw new Error(`HTTP error ${res.status}`);
            const data = await res.json();

            // Discard response if a newer query was initiated
            if (currentReqId !== partySearchRequestId) return;

            const movieList = (data.movies || data.results || []);
            if (movieList.length > 0) {
                resultsEl.innerHTML = "";
                movieList.slice(0, 10).forEach(m => {
                    const poster = m.poster && m.poster !== "None" ? m.poster : "https://via.placeholder.com/150x225/231224/f3e5ab?text=Poster";
                    const item = document.createElement("div");
                    item.className = "party-search-result-item";
                    const mId = m.movieId || m.movie_id || (m.tmdb_id ? `tmdb:${m.tmdb_id}` : "");
                    const title = m.title || "Movie";
                    const rd = m.release_date || "";
                    const year = m.release_year || (rd && rd.length >= 4 ? rd.slice(0, 4) : "");
                    item.onclick = () => selectPartyMovie(mId, title, poster, year);
                    item.innerHTML = `
                        <div class="party-search-item-left">
                            <img class="party-search-thumb" src="${poster}" alt="${escapeHTML(title)}" onerror="this.onerror=null;this.src='https://via.placeholder.com/150x225/231224/f3e5ab?text=No+Poster';">
                            <div>
                                <div class="party-search-item-title">${escapeHTML(title)}</div>
                                <div class="party-search-item-year">${escapeHTML(year)}</div>
                            </div>
                        </div>
                        <button type="button" class="secondary-button" style="padding:6px 14px; font-size:0.82rem;">Select Movie</button>
                    `;
                    resultsEl.appendChild(item);
                });
            } else {
                resultsEl.innerHTML = '<p class="note">No matching movies found in catalog.</p>';
            }
        } catch (e) {
            if (e.name === "AbortError") {
                return;
            }
            if (currentReqId === partySearchRequestId) {
                console.error("Party movie search error:", e);
                resultsEl.innerHTML = '<p class="note error-msg">Error searching movies. Please try again.</p>';
            }
        }
    }, 280);
}

function selectPartyMovie(movieId, title, poster, year) {
    partySelectedMovieData = { id: String(movieId), title: title, poster: poster, year: year };
    const preview = document.getElementById("party-selected-preview");
    const previewImg = document.getElementById("party-selected-poster");
    const previewTitle = document.getElementById("party-selected-title");
    const previewYear = document.getElementById("party-selected-year");
    const finishBtn = document.getElementById("party-create-finish-btn");

    if (preview) preview.style.display = "block";
    if (previewImg) previewImg.src = poster;
    if (previewTitle) previewTitle.textContent = title;
    if (previewYear) previewYear.textContent = year || "";
    if (finishBtn) finishBtn.disabled = false;
}

async function finalizeCreateParty() {
    if (!partySelectedMovieData) {
        alert("Please select exactly one movie for the party.");
        return;
    }

    try {
        const payload = {
            party_name: window.partyDraftName || "Watch Party",
            host_name: window.partyDraftHost || "Host",
            movie_id: partySelectedMovieData.id,
            movie_title: partySelectedMovieData.title,
            movie_poster: partySelectedMovieData.poster,
            movie_year: partySelectedMovieData.year
        };

        const res = await fetch("/party/create", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });

        const data = await res.json();
        if (data.success) {
            closePartyModals();
            currentActivePartyCode = data.party_code;
            openPartyRoom(data.party_code);
        } else {
            alert(data.error || "Failed to create party room.");
        }
    } catch (e) {
        console.error("Create party error:", e);
        alert("Error creating party room.");
    }
}

function openJoinPartyModal() {
    closePartyModals();
    const modal = document.getElementById("party-join-modal");
    if (modal) {
        modal.style.display = "flex";
        const nameInput = document.getElementById("party-join-name-input");
        if (nameInput && currentUser && currentUser.name) {
            nameInput.value = currentUser.name;
        }
    }
}

async function submitJoinParty(event) {
    if (event) event.preventDefault();
    const codeInput = document.getElementById("party-join-code-input");
    const nameInput = document.getElementById("party-join-name-input");
    const code = (codeInput ? codeInput.value : "").trim().toUpperCase();
    const displayName = (nameInput ? nameInput.value : "").trim();

    if (!code || !displayName) {
        alert("Please enter both your display name and the party code.");
        return;
    }

    try {
        const res = await fetch("/party/join", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ party_code: code, display_name: displayName })
        });
        const data = await res.json();
        if (data.success) {
            closePartyModals();
            currentActivePartyCode = code;
            openPartyRoom(code);
        } else {
            alert(data.error || "Could not join party.");
        }
    } catch (e) {
        console.error("Join party error:", e);
        alert("Error joining party.");
    }
}

function closePartyModals() {
    const modals = [
        "party-create-step1-modal",
        "party-create-step2-modal",
        "party-join-modal"
    ];
    modals.forEach(id => {
        const el = document.getElementById(id);
        if (el) el.style.display = "none";
    });
}

function openPartyRoom(code) {
    currentActivePartyCode = code;
    showSection("party-section");

    const landing = document.getElementById("party-landing-view");
    const panel = document.getElementById("party-room-panel");
    if (landing) landing.style.display = "none";
    if (panel) panel.style.display = "flex";

    // Immediate poll & interval
    pollPartyRoom(code);
    clearInterval(partyPollInterval);
    partyPollInterval = setInterval(() => pollPartyRoom(code), 3000);
}

async function pollPartyRoom(code) {
    if (!code) return;
    try {
        const res = await fetch(`/party/${encodeURIComponent(code)}`);
        if (res.status === 403) {
            clearInterval(partyPollInterval);
            alert("You must join this party room with the invitation code before accessing it.");
            goHome();
            return;
        }
        const data = await res.json();
        if (data.success && data.party) {
            const party = data.party;
            const participants = data.participants || [];

            // Header info
            const titleEl = document.getElementById("party-room-title");
            const hostEl = document.getElementById("party-room-host");
            const codeEl = document.getElementById("party-room-code");
            const statusEl = document.getElementById("party-status-badge");

            if (titleEl) titleEl.textContent = party.name;
            if (hostEl) hostEl.textContent = party.host_name;
            if (codeEl) codeEl.textContent = party.code;
            if (statusEl) {
                statusEl.textContent = party.status;
                if (party.status === "STARTED") {
                    statusEl.style.background = "rgba(34, 197, 94, 0.35)";
                    statusEl.style.color = "#4ade80";
                }
            }

            // Selected Movie
            const posterEl = document.getElementById("party-room-movie-poster");
            const mTitleEl = document.getElementById("party-room-movie-title");
            const mYearEl = document.getElementById("party-room-movie-year");
            const watchWrap = document.getElementById("party-movie-watch-now-wrap");
            const watchLink = document.getElementById("party-movie-watch-now");

            if (party.selected_movie) {
                if (posterEl && party.selected_movie.poster) posterEl.src = party.selected_movie.poster;
                if (mTitleEl) mTitleEl.textContent = party.selected_movie.title;
                if (mYearEl) mYearEl.textContent = party.selected_movie.year || "2023";
            }

            if (party.status === "STARTED") {
                const playerCard = document.getElementById("party-player-card");
                const reactionsCard = document.getElementById("party-reactions-card");
                if (playerCard) playerCard.style.display = "flex";
                if (reactionsCard) reactionsCard.style.display = "flex";

                if (typeof partyController !== "undefined") {
                    if (partyController.roomCode !== code) {
                        partyController.init(code, party.is_host, data.playback_state, data.playback_source);
                        loadPartyChatHistory(code);
                    } else if (data.playback_state) {
                        partyController.applyAuthoritativeState(data.playback_state);
                    }
                }

                if (data.watch_now_url && !data.playback_source) {
                    if (watchWrap) watchWrap.style.display = "block";
                    if (watchLink) watchLink.href = data.watch_now_url;
                }
            } else {
                const playerCard = document.getElementById("party-player-card");
                const reactionsCard = document.getElementById("party-reactions-card");
                if (playerCard) playerCard.style.display = "none";
                if (reactionsCard) reactionsCard.style.display = "none";
                loadPartyChatHistory(code);
            }

            // Viewers list
            const viewersList = document.getElementById("party-viewers-list");
            if (viewersList) {
                viewersList.innerHTML = "";
                participants.forEach(p => {
                    const row = document.createElement("div");
                    row.className = "party-viewer-row";
                    const isReady = (p.ready_status === "READY");
                    const statusClass = isReady ? "ready" : "waiting";
                    const statusText = isReady ? "READY" : "WAITING";
                    const hostTag = p.is_host ? '<span style="color:#d4af37; font-size:0.75rem; margin-left:6px;">(Host)</span>' : '';
                    const youTag = p.is_me ? '<span style="color:#f3e5ab; font-size:0.75rem; margin-left:6px;">(You)</span>' : '';

                    row.innerHTML = `
                        <div class="party-viewer-name">
                            <i class="bi bi-person-circle"></i>
                            <span>${escapeHTML(p.display_name)}</span>
                            ${hostTag}
                            ${youTag}
                        </div>
                        <span class="party-viewer-status-badge ${statusClass}">${statusText}</span>
                    `;
                    viewersList.appendChild(row);
                });
            }

            // Ready Button
            const readyBtn = document.getElementById("party-ready-toggle-btn");
            const me = participants.find(p => p.is_me);
            if (readyBtn && me) {
                if (me.ready_status === "READY") {
                    readyBtn.innerHTML = '<i class="bi bi-check-circle-fill"></i> You are Ready!';
                    readyBtn.style.background = "#22c55e";
                    readyBtn.style.borderColor = "#22c55e";
                } else {
                    readyBtn.innerHTML = '<i class="bi bi-check-circle"></i> Ready to Join';
                    readyBtn.style.background = "";
                    readyBtn.style.borderColor = "";
                }
            }

            // Start Movie Gating (Server Enforced)
            const startBtn = document.getElementById("party-start-btn");
            const gatingNote = document.getElementById("party-gating-note");

            if (startBtn) {
                startBtn.disabled = !data.can_start;
                if (!party.is_host) {
                    startBtn.style.display = "none";
                } else {
                    startBtn.style.display = "inline-flex";
                }
            }

            if (gatingNote) {
                if (party.status === "STARTED") {
                    gatingNote.textContent = "Movie is in progress! Enjoy watching.";
                    gatingNote.style.color = "#4ade80";
                } else if (!party.is_host) {
                    gatingNote.textContent = "Waiting for the host to start movie when all viewers are ready.";
                    gatingNote.style.color = "#c9b9c9";
                } else if (data.can_start) {
                    gatingNote.textContent = "All viewers are ready! You can now start the movie.";
                    gatingNote.style.color = "#f3e5ab";
                } else if (data.participant_count < 2) {
                    gatingNote.textContent = "Waiting for at least one more friend to join with your party code.";
                    gatingNote.style.color = "#c9b9c9";
                } else {
                    gatingNote.textContent = "Waiting for all joined viewers (and you) to mark themselves Ready.";
                    gatingNote.style.color = "#fbbf24";
                }
            }
        }
    } catch (e) {
        console.error("Party poll error:", e);
    }
}

async function togglePartyParticipantReady() {
    if (!currentActivePartyCode) return;
    try {
        const res = await fetch(`/party/${encodeURIComponent(currentActivePartyCode)}/ready`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({})
        });
        const data = await res.json();
        if (data.success) {
            pollPartyRoom(currentActivePartyCode);
        }
    } catch (e) {
        console.error("Toggle ready error:", e);
    }
}

async function triggerHostStartParty() {
    if (!currentActivePartyCode) return;
    try {
        const res = await fetch(`/party/${encodeURIComponent(currentActivePartyCode)}/start`, {
            method: "POST",
            headers: { "Content-Type": "application/json" }
        });
        const data = await res.json();
        if (data.success) {
            pollPartyRoom(currentActivePartyCode);
            if (data.watch_now_url) {
                window.open(data.watch_now_url, "_blank");
            }
        } else {
            alert(data.error || "Cannot start movie yet.");
        }
    } catch (e) {
        console.error("Start party error:", e);
        alert("Error starting movie.");
    }
}

/* =========================================================
   STAGE 5: SHARED PLAYBACK, CHAT & REACTION HANDLERS
========================================================= */

function toggleHostPlayPause() {
    if (!partyController || !partyController.isHost || !partyController.state) return;
    const isPlaying = (partyController.state.playback_status === "PLAYING");
    const cmd = isPlaying ? "PAUSE" : "PLAY";
    partyController.sendHostCommand(cmd);
}

function onSeekSliderInput(val) {
    if (!partyController) return;
    partyController.isSeeking = true;
    const timeDisplay = document.getElementById("party-current-time-display");
    const dur = partyController.adapter ? partyController.adapter.getDuration() : 0;
    if (timeDisplay && typeof formatTimeSeconds === "function") {
        timeDisplay.textContent = `${formatTimeSeconds(parseFloat(val))} / ${formatTimeSeconds(dur)}`;
    }
}

function onSeekSliderChange(val) {
    if (!partyController) return;
    const targetPos = parseFloat(val);
    partyController.sendHostCommand("SEEK", { position: targetPos });
    partyController.isSeeking = false;
}

function onHostSpeedChange(rate) {
    if (!partyController) return;
    partyController.sendHostCommand("RATE", { rate: parseFloat(rate) });
}

async function sendPartyEmoji(emoji) {
    if (!currentActivePartyCode) return;
    if (typeof renderFloatingReaction === "function") {
        renderFloatingReaction(emoji, "You");
    }
    try {
        await fetch(`/party/${encodeURIComponent(currentActivePartyCode)}/react`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ emoji: emoji })
        });
    } catch (e) {
        console.error("Send emoji error:", e);
    }
}

async function submitPartyChat(e) {
    if (e) e.preventDefault();
    if (!currentActivePartyCode) return;
    const input = document.getElementById("party-chat-input");
    if (!input) return;
    const msg = input.value.trim();
    if (!msg) return;

    input.value = "";
    try {
        const res = await fetch(`/party/${encodeURIComponent(currentActivePartyCode)}/chat`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ message: msg })
        });
        const data = await res.json();
        if (data.success && data.message) {
            if (typeof appendChatMessageToUi === "function") {
                appendChatMessageToUi(data.message);
            }
        } else if (data.error) {
            alert(data.error);
        }
    } catch (err) {
        console.error("Chat submit error:", err);
    }
}

let loadedChatMsgIds = new Set();
async function loadPartyChatHistory(code) {
    if (!code) return;
    try {
        const res = await fetch(`/party/${encodeURIComponent(code)}/chat?limit=50`);
        const data = await res.json();
        if (data.success && Array.isArray(data.messages)) {
            data.messages.forEach(msg => {
                if (!loadedChatMsgIds.has(msg.id)) {
                    loadedChatMsgIds.add(msg.id);
                    if (typeof appendChatMessageToUi === "function") {
                        appendChatMessageToUi(msg);
                    }
                }
            });
        }
    } catch (e) {
        console.error("Load chat error:", e);
    }
}
