# 🎬 PlayNest — Movie Discovery & Watch Party Platform

**Discover movies. Explore streaming options. Watch together.**

PlayNest is a movie discovery and streaming web application built with React and Vite. It allows users to explore movies and TV shows, search for titles, manage personal watchlists, track viewing history, and create real-time Watch Party rooms with friends.

The application integrates The Movie Database (TMDB) for movie metadata and uses a Cloudflare Worker with Durable Objects and WebSockets to support Watch Party functionality.

**Live Demo:** https://playnest-snowy.vercel.app

**GitHub Repository:** https://github.com/sehajdeep-dot/ucs503p-202627odd-Preference-Driven-Movie-Recommendation-System

---

## ✨ Features

### 1. Movie Discovery & Exploration

- Browse trending, popular and top-rated movies.
- Explore upcoming and currently playing movies.
- Discover TV shows through dedicated categories.
- Browse movies and shows by genre.
- View movie posters, backdrops, ratings, release years and descriptions.
- Explore detailed movie information.
- Search for movies and TV shows.
- View cast information and movie credits.

### 2. Streaming Experience

- Watch movies through embedded video players.
- Switch between supported streaming providers.
- Dedicated movie and TV show watch pages.
- Season and episode selection for TV shows.
- Persistent streaming provider preferences.
- Responsive video player interface.

### 3. Watch Party

Watch Party allows users to create rooms and enjoy movies together.

**Room Management**
- Create a Watch Party room.
- Join an existing room using a unique six-character room code.
- Share room links with participants.
- Host and participant roles.
- Automatic host promotion when the host leaves.

**Real-Time Synchronization**
- Cloudflare Worker backend.
- Durable Objects for room state management.
- WebSocket-based real-time communication.
- Host-driven playback synchronization.
- Play, pause and seek event communication.
- Playback drift correction.
- Request Sync functionality for participants.

**Communication**
- Real-time text chat.
- Participant list.
- Voice chat using WebRTC.
- Host screen sharing.
- Screen-sharing quality controls and stream statistics.

### 4. Personalization

- My List for saving favourite titles.
- Watch History.
- Persistent user preferences.
- Local browser storage for personal application data.
- Add and remove movies from the watchlist.

### 5. Authentication

- Login and logout functionality.
- Protected routes.
- Persistent browser login session.
- Admin demo authentication.

### 6. User Experience

- Responsive interface.
- Cinematic movie artwork.
- Interactive movie cards.
- Hover effects and transitions.
- Loading skeletons.
- Error and retry states.
- Empty-state handling.
- Mobile-friendly navigation.

---

## 🛠 Technology Stack

| Layer | Technologies |
|---|---|
| Frontend | React 19, JavaScript |
| Build Tool | Vite |
| Styling | Tailwind CSS v4 |
| Routing | React Router 7 |
| Movie Data | TMDB API |
| Backend | Cloudflare Workers |
| Real-Time Communication | WebSockets |
| Room Management | Cloudflare Durable Objects |
| Screen Sharing | WebRTC |
| Video Playback | Embedded streaming providers |
| Deployment | Vercel and Cloudflare |

---

## 🏗 System Architecture

PlayNest follows a frontend-plus-serverless-backend architecture.

```text
                  USER
                   |
                   v
             Vercel Hosting
                   |
                   v
           React + Vite Frontend
                   |
          +--------+--------+
          |                 |
          v                 v
       TMDB API       Cloudflare Worker
                            |
                            v
                      WebSocket Server
                            |
                            v
                    Durable Objects
                            |
                            v
                      PartyRoom
                            |
                +-----------+-----------+
                |           |           |
                v           v           v
             Playback     Chat       Participants
              Sync
```

### Frontend

The React application handles:
- User interface and navigation.
- Movie discovery and search.
- User preferences and watchlists.
- Authentication state.
- Watch Party room interfaces.
- Player embedding and playback controls.

### Backend

The Cloudflare Worker handles real-time Watch Party communication.

Cloudflare Durable Objects maintain individual room state and coordinate connected participants through WebSockets.

### External Movie Data

TMDB provides movie and TV show information, including:
- Titles.
- Posters and backdrops.
- Descriptions.
- Ratings.
- Genres.
- Release dates.
- Cast and credits.

---

## 📁 Project Structure

```text
PlayNest/
│
├── public/
│   ├── icons.svg
│   ├── favicon.svg
│   └── manifest.webmanifest
│
├── server/
│   ├── src/
│   │   └── index.js
│   └── wrangler.toml
│
├── src/
│   ├── api/
│   │   ├── tmdb.js
│   │   └── dataService.js
│   │
│   ├── assets/
│   │
│   ├── components/
│   │   ├── Navbar.jsx
│   │   ├── MovieCard.jsx
│   │   ├── PlayerEmbed.jsx
│   │   ├── CreatePartyModal.jsx
│   │   ├── JoinPartyModal.jsx
│   │   ├── ChatPanel.jsx
│   │   └── PeoplePanel.jsx
│   │
│   ├── context/
│   │   ├── AuthContext.jsx
│   │   ├── PartySyncContext.jsx
│   │   ├── MyListContext.jsx
│   │   ├── HistoryContext.jsx
│   │   └── PreferencesContext.jsx
│   │
│   ├── hooks/
│   │   ├── usePartyPlaybackSync.js
│   │   ├── useWebRTCShare.js
│   │   ├── useVoiceChat.js
│   │   └── useLocalStorage.js
│   │
│   ├── pages/
│   │   ├── HomePage.jsx
│   │   ├── MoviesPage.jsx
│   │   ├── SearchPage.jsx
│   │   ├── WatchPartyPage.jsx
│   │   ├── WatchPartyRoom.jsx
│   │   ├── LoginPage.jsx
│   │   ├── MyListPage.jsx
│   │   └── HistoryPage.jsx
│   │
│   ├── App.jsx
│   ├── main.jsx
│   └── index.css
│
├── .env.example
├── .gitignore
├── index.html
├── package.json
├── package-lock.json
├── vercel.json
├── vite.config.js
└── README.md
```

---

## 🚀 Getting Started

### Prerequisites

- Node.js (compatible with the installed Vite version).
- npm.
- A TMDB API key for live movie catalog access.
- Cloudflare account for Watch Party backend development.
- Vercel account for frontend deployment.

### 1. Clone the Repository

```bash
git clone https://github.com/sehajdeep-dot/ucs503p-202627odd-Preference-Driven-Movie-Recommendation-System.git
```

### 2. Navigate to PlayNest

```bash
cd ucs503p-202627odd-Preference-Driven-Movie-Recommendation-System/PlayNest
```

### 3. Install Dependencies

```bash
npm install
```

### 4. Configure Environment Variables

Create a `.env` file inside the PlayNest directory.

```env
VITE_TMDB_API_KEY=your_tmdb_api_key
VITE_PARTY_WS_URL=wss://your-cloudflare-worker.workers.dev
```

Use your own valid TMDB API key.

Never commit personal credentials or secret files to GitHub.

### 5. Start the Development Server

```bash
npm run dev
```

Open:

```text
http://localhost:5173
```

### 6. Build for Production

```bash
npm run build
```

### 7. Preview the Production Build

```bash
npm run preview
```

---

## ☁️ Cloudflare Worker Deployment

The Watch Party backend is deployed using Cloudflare Workers and Durable Objects.

### Backend configuration

The Worker uses:

- Worker name: `streambox-party`
- Durable Object class: `PartyRoom`
- Binding: `PARTY_ROOMS`
- SQLite-backed Durable Objects migration.

### Login

```bash
npx wrangler login
```

### Deploy

From the repository root:

```bash
npx wrangler deploy --config PlayNest/server/wrangler.toml
```

The production Worker endpoint is:

```text
https://streambox-party.playnest-party.workers.dev
```

WebSocket endpoint:

```text
wss://streambox-party.playnest-party.workers.dev
```

The frontend must use the deployed WebSocket endpoint through `VITE_PARTY_WS_URL`.

---

## ▲ Vercel Deployment

PlayNest frontend is deployed on Vercel.

**Production URL:**

https://playnest-snowy.vercel.app

### Vercel configuration

| Setting | Value |
|---|---|
| Framework | Vite |
| Root Directory | PlayNest |
| Install Command | npm install |
| Build Command | npm run build |
| Output Directory | dist |

Configure the required production environment variables in Vercel Project Settings.

After changing environment variables, create a new production deployment.

---

## 🔐 Authentication

PlayNest includes a demonstration login system.

Demo credentials:

```text
Username: admin
Password: admin123
```

**Security note:** This is demonstration authentication implemented on the client side. It is not a production-grade identity or access-control system. Do not use these credentials or this authentication implementation for sensitive accounts.

---

## 🧪 Testing & Verification

The application has undergone production smoke testing.

| Test | Reported Result |
|---|---|
| Production homepage | Passed |
| Login and logout | Passed |
| Movie discovery | Passed |
| Movie details | Passed |
| My List | Passed |
| SPA routing and refresh | Passed |
| Watch Party room creation | Passed |
| Cloudflare Worker health | Passed |
| WebSocket room join | Passed |
| Player iframe rendering | Passed |
| Browser console errors on tested pages | 0 reported |
| Two-computer synchronization | Not tested |

Testing results describe the verified deployment at the time of testing. External APIs and third-party streaming providers may change independently.

---

## ⚠️ Important Notes & Limitations

1. **TMDB:** A valid API key is required for live catalog access. The application includes a fallback demo catalog.
2. **Authentication:** The included admin login is for demonstration purposes only.
3. **Streaming providers:** Video embeds are provided by third-party services. Availability and playback may vary.
4. **Watch Party:** Room creation and single-browser WebSocket connectivity have been tested. Cross-device real-time synchronization requires separate testing.
5. **Browser permissions:** Voice chat and screen sharing require browser permissions and compatible devices.
6. **API credentials:** Frontend variables prefixed with `VITE_` are exposed in the client bundle. They must not contain private server-side secrets.

---

## 📜 License

This project is distributed under the MIT License. Refer to the `LICENSE` file for details.

## 🙏 Acknowledgements

- [TMDB](https://www.themoviedb.org/) — Movie and TV metadata.
- [React](https://react.dev/) — Frontend library.
- [Vite](https://vite.dev/) — Development and build tooling.
- [Tailwind CSS](https://tailwindcss.com/) — Styling framework.
- [Cloudflare Workers](https://developers.cloudflare.com/workers/) — Serverless backend.
- [Vercel](https://vercel.com/) — Frontend deployment.

*This product uses the TMDB API but is not endorsed or certified by TMDB.*

---

**PlayNest — Discover. Watch. Connect.** 🎬
