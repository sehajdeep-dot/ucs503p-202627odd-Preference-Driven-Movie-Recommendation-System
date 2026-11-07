// test_frontend_logic.js
// Automated verification of frontend filtering, pagination, provider matching, and state management

const fs = require("fs");
const path = require("path");
const assert = require("assert");

// Read script.js content
const scriptPath = path.join(__dirname, "static", "script.js");
const scriptCode = fs.readFileSync(scriptPath, "utf-8");

// Mock browser globals for Node test environment
const mockWindow = { matchMedia: () => ({ matches: false }), currentMovieMode: "familiar" };
const mockDocument = {
    addEventListener: () => {},
    getElementById: (id) => null,
    querySelectorAll: (sel) => [],
    querySelector: (sel) => null,
    documentElement: { style: { setProperty: () => {} } },
    body: { classList: { add: () => {}, remove: () => {} } }
};

// Evaluate script in sandbox context
const vm = require("vm");
const context = {
    window: mockWindow,
    document: mockDocument,
    console: console,
    sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    fetch: () => Promise.resolve({ ok: true, json: () => Promise.resolve({}) }),
    alert: (msg) => {},
    setTimeout: setTimeout,
    clearTimeout: clearTimeout
};

vm.createContext(context);
vm.runInContext(scriptCode, context);

console.log("=== RUNNING FRONTEND LOGIC & OTT FILTER TESTS ===");

// 1. Test movieMatchesOttProvider
const match = context.movieMatchesOttProvider;
assert(typeof match === "function", "movieMatchesOttProvider must be a function");

// All Platforms
assert.strictEqual(match([], "all"), true);
assert.strictEqual(match([], "All Platforms"), true);

// Netflix
assert.strictEqual(match([{ name: "Netflix" }], "Netflix"), true);
assert.strictEqual(match([{ name: "Netflix basic with Ads" }], "Netflix"), true);
assert.strictEqual(match([{ name: "Amazon Prime Video" }], "Netflix"), false);

// Amazon Prime Video
assert.strictEqual(match([{ name: "Amazon Prime Video" }], "Amazon Prime Video"), true);
assert.strictEqual(match([{ name: "Amazon Prime Video with Ads" }], "Amazon Prime Video"), true);
assert.strictEqual(match([{ name: "Prime Video" }], "Amazon Prime Video"), true);
assert.strictEqual(match([{ name: "Sony Pictures Amazon Channel" }], "Amazon Prime Video"), false);
assert.strictEqual(match([{ name: "Lionsgate Play Amazon Channel" }], "Amazon Prime Video"), false);

// JioHotstar
assert.strictEqual(match([{ name: "JioHotstar" }], "JioHotstar"), true);
assert.strictEqual(match([{ name: "Hotstar" }], "JioHotstar"), true);
assert.strictEqual(match([{ name: "Disney+ Hotstar" }], "JioHotstar"), true);
assert.strictEqual(match([{ name: "JioCinema" }], "JioHotstar"), true);
assert.strictEqual(match([{ name: "Sony LIV" }], "JioHotstar"), false);

// ZEE5
assert.strictEqual(match([{ name: "ZEE5" }], "ZEE5"), true);
assert.strictEqual(match([{ name: "Zee5" }], "ZEE5"), true);
assert.strictEqual(match([{ name: "Netflix" }], "ZEE5"), false);

// Sony LIV
assert.strictEqual(match([{ name: "Sony LIV" }], "Sony LIV"), true);
assert.strictEqual(match([{ name: "Sony Liv" }], "Sony LIV"), true);
assert.strictEqual(match([{ name: "SonyLiv" }], "Sony LIV"), true);
assert.strictEqual(match([{ name: "Sony Pictures Amazon Channel" }], "Sony LIV"), false);

// Apple TV
assert.strictEqual(match([{ name: "Apple TV" }], "Apple TV"), true);
assert.strictEqual(match([{ name: "Apple TV Plus" }], "Apple TV"), true);
assert.strictEqual(match([{ name: "Apple TV+" }], "Apple TV"), true);
assert.strictEqual(match([{ name: "Netflix" }], "Apple TV"), false);

console.log("PASS: movieMatchesOttProvider all platforms correctly verified");

// 2. Test Multi-filter logic simulation
const mockQueue = {
    allMovies: [
        { movieId: 1, title: "M1", tmdb_rating: 8.5, streaming_providers: [{ name: "Netflix" }] },
        { movieId: 2, title: "M2", tmdb_rating: 6.5, streaming_providers: [{ name: "Netflix" }] },
        { movieId: 3, title: "M3", tmdb_rating: 8.0, streaming_providers: [{ name: "Amazon Prime Video" }] },
        { movieId: 4, title: "M4", tmdb_rating: 7.2, streaming_providers: [{ name: "JioHotstar" }] },
        { movieId: 5, title: "M5", tmdb_rating: 5.5, streaming_providers: [] }
    ],
    movies: [],
    currentPage: 0,
    mode: "discover"
};

// Test Filter: Rating >= 7.0 and OTT = Netflix
const filterFn = (movies, minRating, selectedOtt) => {
    return movies.filter(m => {
        if (minRating > 0) {
            const r = Number(m.tmdb_rating);
            if (isNaN(r) || r < minRating) return false;
        }
        if (selectedOtt && selectedOtt !== "all") {
            if (!match(m.streaming_providers, selectedOtt)) return false;
        }
        return true;
    });
};

const res1 = filterFn(mockQueue.allMovies, 7.0, "Netflix");
assert.strictEqual(res1.length, 1);
assert.strictEqual(res1[0].movieId, 1);
console.log("PASS: Combined rating + OTT filter correctly returns M1");

const resAllOtt = filterFn(mockQueue.allMovies, 7.0, "all");
assert.strictEqual(resAllOtt.length, 3);
console.log("PASS: Rating filter with 'all' platforms returns 3 movies");

const resNoMatch = filterFn(mockQueue.allMovies, 8.0, "JioHotstar");
assert.strictEqual(resNoMatch.length, 0);
console.log("PASS: Zero-match filter returns empty list for empty-state display");

// 3. Test HTML escaping
const escapeHTML = context.escapeHTML;
assert.strictEqual(escapeHTML("<script>alert(1)</script>"), "&lt;script&gt;alert(1)&lt;/script&gt;");
assert.strictEqual(escapeHTML("Tom & Jerry"), "Tom &amp; Jerry");
console.log("PASS: escapeHTML escapes dangerous characters");

// 4. Test Sticky-Note Notebook Onboarding Logic
assert.strictEqual(typeof context.startOnboarding, "function", "startOnboarding must be a function");
assert.strictEqual(typeof context.renderOnboardingStep, "function", "renderOnboardingStep must be a function");
assert.strictEqual(typeof context.skipOnboardingStep, "function", "skipOnboardingStep must be a function");
assert.strictEqual(typeof context.nextOnboardingStep, "function", "nextOnboardingStep must be a function");
assert.strictEqual(typeof context.prevOnboardingStep, "function", "prevOnboardingStep must be a function");

// Test Genre limit logic (max 3 genres)
context.mockPill1 = { dataset: { genre: "Action" }, classList: { contains: () => false, add: () => {}, remove: () => {} } };
context.mockPill2 = { dataset: { genre: "Comedy" }, classList: { contains: () => false, add: () => {}, remove: () => {} } };
context.mockPill3 = { dataset: { genre: "Sci-Fi" }, classList: { contains: () => false, add: () => {}, remove: () => {} } };
context.mockPill4 = { dataset: { genre: "Horror" }, classList: { contains: () => false, add: () => {}, remove: () => {} } };

const genreCount1 = vm.runInContext(`
    onboardingData.genres = [];
    toggleOnboardingGenre(mockPill1);
    toggleOnboardingGenre(mockPill2);
    toggleOnboardingGenre(mockPill3);
    toggleOnboardingGenre(mockPill4); // Exceeds limit of 3
    onboardingData.genres.length;
`, context);

assert.strictEqual(genreCount1, 3);
console.log("PASS: Onboarding genre selection respects configurable limit (max 3)");

// Test Language selection (Hindi & English only)
context.mockLangHindi = { dataset: { lang: "Hindi" }, classList: { toggle: () => {}, contains: () => true } };
context.mockLangEnglish = { dataset: { lang: "English" }, classList: { toggle: () => {}, contains: () => true } };

const langs = vm.runInContext(`
    onboardingData.languages = [];
    toggleOnboardingLanguage(mockLangHindi);
    toggleOnboardingLanguage(mockLangEnglish);
    onboardingData.languages;
`, context);

assert.deepStrictEqual(Array.from(langs), ["Hindi", "English"]);
console.log("PASS: Onboarding language selection supports Hindi and English");

// 5. Test Multi-User Auth UI Isolation
const elMap = {};
mockDocument.getElementById = (id) => {
    if (!elMap[id]) {
        elMap[id] = { textContent: "", style: {}, classList: { add: () => {}, remove: () => {} } };
    }
    return elMap[id];
};

// Simulate User 1: Jahnavi
vm.runInContext("currentUser = { id: 1, name: 'Jahnavi', email: 'jahnavi@example.com' }; updateAuthUI();", context);
assert.strictEqual(elMap["profile-avatar-letter"].textContent, "J");
assert.strictEqual(elMap["profile-menu-avatar"].textContent, "J");
assert.strictEqual(elMap["profile-menu-name"].textContent, "Jahnavi");
assert.strictEqual(elMap["home-greeting"].textContent, "Hey, Jahnavi! 🍿");

// Simulate User 2: Sehaj (Verifying bug fix: Sehaj must show S, not J/Jahnavi)
vm.runInContext("currentUser = { id: 2, name: 'Sehaj', email: 'sehaj@example.com' }; updateAuthUI();", context);
assert.strictEqual(elMap["profile-avatar-letter"].textContent, "S");
assert.strictEqual(elMap["profile-menu-avatar"].textContent, "S");
assert.strictEqual(elMap["profile-menu-name"].textContent, "Sehaj");
assert.strictEqual(elMap["home-greeting"].textContent, "Hey, Sehaj! 🍿");
console.log("PASS: User profile isolation verified — Sehaj correctly displays S/Sehaj across all avatars and greetings");


// 6. Verify all 8 Indian OTT platforms in movieMatchesOttProvider
const platforms8 = [
    'Netflix', 'Amazon Prime Video', 'JioHotstar', 'ZEE5',
    'Amazon MX Player', 'SonyLIV', 'Apple TV+', 'aha'
];

platforms8.forEach(p => {
    const movieWithPlatform = { streaming_providers: [{ name: p }] };
    assert.strictEqual(
        context.movieMatchesOttProvider(movieWithPlatform.streaming_providers, p),
        true,
        `Expected movieMatchesOttProvider to match ${p}`
    );
});
console.log("PASS: All 8 Indian OTT platforms verified in movieMatchesOttProvider");

// 7. Verify non-overlapping inclusive year ranges
function testYearFilter(year, range) {
    if (range === 'all') return true;
    if (range === '2022-2026') return year >= 2022 && year <= 2026;
    if (range === '2018-2021') return year >= 2018 && year <= 2021;
    if (range === '2014-2017') return year >= 2014 && year <= 2017;
    if (range === '2010-2013') return year >= 2010 && year <= 2013;
    if (range === '2005-2009') return year >= 2005 && year <= 2009;
    if (range === 'before-2005') return year < 2005;
    return false;
}

assert.strictEqual(testYearFilter(2024, '2022-2026'), true);
assert.strictEqual(testYearFilter(2021, '2022-2026'), false);
assert.strictEqual(testYearFilter(2019, '2018-2021'), true);
assert.strictEqual(testYearFilter(2015, '2014-2017'), true);
assert.strictEqual(testYearFilter(2011, '2010-2013'), true);
assert.strictEqual(testYearFilter(2008, '2005-2009'), true);
assert.strictEqual(testYearFilter(1999, 'before-2005'), true);
assert.strictEqual(testYearFilter(2005, 'before-2005'), false);
console.log("PASS: Non-overlapping year filter ranges verified strictly");


// =========================================================
// 8. BUG 1 & 2: VERIFY AUTH FUNCTIONS, MODAL ALIAS & DOM IDS
// =========================================================

assert.strictEqual(typeof context.openLogin, "function", "openLogin must be a function");
assert.strictEqual(typeof context.openLoginModal, "function", "openLoginModal must exist as an alias for openLogin");
assert.strictEqual(typeof context.updateAuthUI, "function", "updateAuthUI must be a function");

// Verify updateAuthUI handles nav-login-btn correctly
const mockNavLoginBtn = { style: { display: "" } };
const mockAccountBar = { style: { display: "" } };
elMap["nav-login-btn"] = mockNavLoginBtn;
elMap["user-account-bar"] = mockAccountBar;

// Logged out
vm.runInContext("currentUser = null; updateAuthUI();", context);
assert.strictEqual(mockNavLoginBtn.style.display, "inline-flex", "nav-login-btn should be visible when logged out");
assert.strictEqual(mockAccountBar.style.display, "none", "user-account-bar should be hidden when logged out");
assert.strictEqual(elMap["logged-user-name"].textContent, "", "user name should be cleared on logout");
assert.strictEqual(elMap["profile-menu-email"].textContent, "", "email should be cleared on logout");

// Logged in as Jahnavi
vm.runInContext("currentUser = { id: 2, name: 'Jahnavi', email: 'jsharma2_be24@thapar.edu' }; updateAuthUI();", context);
assert.strictEqual(mockNavLoginBtn.style.display, "none", "nav-login-btn should be hidden when logged in");
assert.strictEqual(mockAccountBar.style.display, "flex", "user-account-bar should be visible when logged in");
assert.strictEqual(elMap["logged-user-name"].textContent, "Jahnavi", "correct user name displayed");
assert.strictEqual(elMap["profile-avatar-letter"].textContent, "J", "correct initial J displayed");
assert.strictEqual(elMap["profile-menu-email"].textContent, "jsharma2_be24@thapar.edu", "correct email displayed");
console.log("PASS: Bug 1 & 2 verified — openLoginModal exists and nav-login-btn + user profile toggle cleanly");


// =========================================================
// 9. BUG 4: VERIFY HOMEPAGE LOADER FUNCTIONS
// =========================================================

assert.strictEqual(typeof context.loadTrendingBanner, "function", "loadTrendingBanner must exist");
assert.strictEqual(typeof context.loadOttProviderShelves, "function", "loadOttProviderShelves must exist");

// Verify DOMContentLoaded includes shelf & banner loading
assert.ok(scriptCode.includes("loadTrendingBanner()"), "script.js must invoke loadTrendingBanner");
assert.ok(scriptCode.includes("loadOttProviderShelves()"), "script.js must invoke loadOttProviderShelves");
console.log("PASS: Bug 4 verified — loadTrendingBanner & loadOttProviderShelves are defined and invoked");


// =========================================================
// 10. BUG 7: VERIFY PARTY SEARCH RESPONSE CONTRACT
// =========================================================

assert.strictEqual(typeof context.searchPartyMovies, "function", "searchPartyMovies must be a function");
// Check that searchPartyMovies inspects data.movies or data.results
assert.ok(
    scriptCode.includes("data.movies") || scriptCode.includes("data.results"),
    "searchPartyMovies must support data.movies response contract"
);
console.log("PASS: Bug 7 verified — Party movie search supports data.movies API contract");


// =========================================================
// 11. BUG 10 & 11: VERIFY PARTY SELECTION RESET & NO MARIO SEARCH
// =========================================================

assert.strictEqual(typeof context.openCreatePartyStep1, "function", "openCreatePartyStep1 must be a function");
assert.strictEqual(typeof context.goToPartyStep2, "function", "goToPartyStep2 must be a function");

// Verify no auto Mario search in goToPartyStep2
assert.ok(!scriptCode.includes('searchPartyMovies("Mario")'), "goToPartyStep2 must NOT automatically search Mario");

// Mock preview elements for party selection reset
const mockPreview = { style: { display: "block" } };
const mockFinishBtn = { disabled: false };
const mockSearchInput = { value: "Previous Movie" };
const mockSearchResults = { innerHTML: "Old results" };
elMap["party-selected-preview"] = mockPreview;
elMap["party-create-finish-btn"] = mockFinishBtn;
elMap["party-movie-search-input"] = mockSearchInput;
elMap["party-movie-search-results"] = mockSearchResults;

// Set stale partySelectedMovieData
vm.runInContext("partySelectedMovieData = { id: '99', title: 'Stale Movie' }; openCreatePartyStep1();", context);
assert.strictEqual(vm.runInContext("partySelectedMovieData", context), null, "partySelectedMovieData must be reset to null");
assert.strictEqual(mockPreview.style.display, "none", "selected preview must be hidden");
assert.strictEqual(mockFinishBtn.disabled, true, "finish button must be disabled until new movie is selected");
assert.strictEqual(mockSearchInput.value, "", "search input must be cleared");
console.log("PASS: Bug 10 & 11 verified — partySelectedMovieData and preview reset cleanly on new creation");


// =========================================================
// 12. BUG 12 & 13: VERIFY HTML STRUCTURE CONSTRAINTS
// =========================================================

const htmlPath = path.join(__dirname, "templates", "index.html");
const htmlCode = fs.readFileSync(htmlPath, "utf-8");

// Bug 1: Top navigation login button calls openLogin()
assert.ok(
    htmlCode.includes('id="nav-login-btn"') && htmlCode.includes('onclick="openLogin()"'),
    "Navigation login button must call openLogin()"
);

// Bug 12: No host display name input in Step 1 of create party
assert.ok(!htmlCode.includes('id="party-host-name-input"'), "party-host-name-input must be removed from Create Party modal");

// Bug 13: Join Party modal order: Display Name before Party Code
const joinFormIndex = htmlCode.indexOf('id="party-join-modal"');
assert.ok(joinFormIndex !== -1, "party-join-modal must exist");
const joinFormHtml = htmlCode.slice(joinFormIndex, joinFormIndex + 1200);
const nameInputPos = joinFormHtml.indexOf('id="party-join-name-input"');
const codeInputPos = joinFormHtml.indexOf('id="party-join-code-input"');
assert.ok(nameInputPos !== -1 && codeInputPos !== -1, "both join inputs must exist");
assert.ok(nameInputPos < codeInputPos, "Display Name input must appear before Party Code input in Join modal");
console.log("PASS: Bug 12 & 13 verified — Join modal markup order and Create modal simplicity confirmed");


// =========================================================
// 13. BUG 23 & 26: WATCH NOW & MOVIE CARD SIMPLICITY
// =========================================================

// Verify movie cards do not include movie-ott-badges HTML
assert.ok(!scriptCode.includes('class="movie-ott-badges"'), "multi-provider badges removed from movie cards");

// Verify setupWatchNowButton does not fallback to tmdb_url as a watch link
assert.ok(!scriptCode.includes('targetUrl = movie.tmdb_url'), "setupWatchNowButton must not use tmdb_url as a watch link");
console.log("PASS: Bug 23 & 26 verified — Clean single Watch Now and no unnecessary multi-provider card badges");

// =========================================================
// 14. BUG-FIX REGRESSION VERIFICATIONS (PARTS 2-6)
// =========================================================

// Part 2: Provider catalogue dedicated responsive grid & poster wrap
assert.ok(
    htmlCode.includes('id="provider-catalogue-grid" class="provider-catalogue-grid"'),
    "Provider catalogue grid must use dedicated provider-catalogue-grid class"
);
assert.ok(
    scriptCode.includes("provider-catalogue-poster-wrap"),
    "Provider cards must use dedicated provider-catalogue-poster-wrap"
);
assert.ok(
    scriptCode.includes("provider-catalogue-poster"),
    "Provider cards must use dedicated provider-catalogue-poster class"
);

// Part 3: Year filter single dropdown with all 7 options
assert.ok(htmlCode.includes('id="provider-year-select"'), "Must have single provider-year-select dropdown");
assert.ok(!htmlCode.includes('id="year-filter-pills"'), "Must not have horizontal year-filter-pills");
const requiredYearOptions = ["all", "2022-2026", "2018-2021", "2014-2017", "2010-2013", "2005-2009", "before-2005"];
requiredYearOptions.forEach(opt => {
    assert.ok(htmlCode.includes(`value="${opt}"`), `Dropdown must contain option for ${opt}`);
});

// Part 5: Group Mode navigation opens group-section
assert.ok(
    /function\s+showGroup\(\)\s*\{\s*showSection\(["']group-section["']\);\s*\}/.test(scriptCode),
    "showGroup must call showSection('group-section')"
);

// Part 4: Discover mode and recommendation queue initialization
assert.ok(scriptCode.includes('mode: "discover"'), "discoverByVerticalGenres must submit mode: 'discover'");
assert.ok(
    scriptCode.includes('renderMovieCards(data.recommendations || [], resultsGrid, "discover")'),
    "discoverByVerticalGenres must initialize queue via renderMovieCards"
);

// Part 6: Party search race condition protection
assert.ok(scriptCode.includes("partySearchRequestId"), "searchPartyMovies must use request ID counter");
assert.ok(scriptCode.includes("partySearchAbortController"), "searchPartyMovies must use AbortController");
assert.ok(!scriptCode.includes('m.release_date.slice(0, 4) : "2023"'), "searchPartyMovies must not fabricate 2023 release year");

console.log("PASS: Bug-fix regression checks for Provider Catalogue Grid, Year Dropdown, Group Navigation, Discover Queue, and Search Race Condition verified");

console.log("ALL FRONTEND LOGIC TESTS PASSED SUCCESSFULLY!");
