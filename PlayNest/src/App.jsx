import { BrowserRouter, Routes, Route, useLocation } from 'react-router-dom'
import { AuthProvider, useAuth } from './context/AuthContext.jsx'
import { ApiKeyProvider } from './context/ApiKeyContext.jsx'
import { MyListProvider } from './context/MyListContext.jsx'
import { HistoryProvider } from './context/HistoryContext.jsx'
import { RatingsProvider } from './context/RatingsContext.jsx'
import { PlayerProvider } from './context/PlayerContext.jsx'
import { ProviderProvider } from './context/ProviderContext.jsx'
import { PreferencesProvider } from './context/PreferencesContext.jsx'
import ProtectedRoute from './components/ProtectedRoute.jsx'
import Navbar from './components/Navbar.jsx'
import Footer from './components/Footer.jsx'
import VideoModal from './components/VideoModal.jsx'
import ScrollToTop from './components/ScrollToTop.jsx'
import LoginPage from './pages/LoginPage.jsx'
import HomePage from './pages/HomePage.jsx'
import SearchPage from './pages/SearchPage.jsx'
import MyListPage from './pages/MyListPage.jsx'
import HistoryPage from './pages/HistoryPage.jsx'
import GenrePage from './pages/GenrePage.jsx'
import MoviesPage from './pages/MoviesPage.jsx'
import SeriesPage from './pages/SeriesPage.jsx'
import WatchPage from './pages/WatchPage.jsx'
import SettingsPage from './pages/SettingsPage.jsx'
import WatchPartyPage from './pages/WatchPartyPage.jsx'
import WatchPartyRoom from './pages/WatchPartyRoom.jsx'

function AppContent() {
  const location = useLocation()
  const { isAuthenticated } = useAuth()
  const isLoginPage = location.pathname === '/login'

  return (
    <div className="flex min-h-screen flex-col bg-ink">
      <ScrollToTop />
      {!isLoginPage && isAuthenticated && <Navbar />}
      <main className="flex-1">
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/" element={<ProtectedRoute><HomePage /></ProtectedRoute>} />
          <Route path="/search" element={<ProtectedRoute><SearchPage /></ProtectedRoute>} />
          <Route path="/movies" element={<ProtectedRoute><MoviesPage /></ProtectedRoute>} />
          <Route path="/series" element={<ProtectedRoute><SeriesPage /></ProtectedRoute>} />
          <Route path="/watch/:type/:id" element={<ProtectedRoute><WatchPage /></ProtectedRoute>} />
          <Route path="/party" element={<ProtectedRoute><WatchPartyPage /></ProtectedRoute>} />
          <Route path="/party/:code" element={<ProtectedRoute><WatchPartyRoom /></ProtectedRoute>} />
          <Route path="/mylist" element={<ProtectedRoute><MyListPage /></ProtectedRoute>} />
          <Route path="/history" element={<ProtectedRoute><HistoryPage /></ProtectedRoute>} />
          <Route path="/settings" element={<ProtectedRoute><SettingsPage /></ProtectedRoute>} />
          <Route path="/genre/:id" element={<ProtectedRoute><GenrePage /></ProtectedRoute>} />
          <Route path="*" element={<ProtectedRoute><HomePage /></ProtectedRoute>} />
        </Routes>
      </main>
      {!isLoginPage && isAuthenticated && <Footer />}
      {!isLoginPage && isAuthenticated && <VideoModal />}
    </div>
  )
}

export default function App() {
  return (
    <BrowserRouter basename={import.meta.env.BASE_URL}>
      <AuthProvider>
        <ApiKeyProvider>
          <PreferencesProvider>
            <MyListProvider>
              <HistoryProvider>
                <RatingsProvider>
                  <ProviderProvider>
                    <PlayerProvider>
                      <AppContent />
                    </PlayerProvider>
                  </ProviderProvider>
                </RatingsProvider>
              </HistoryProvider>
            </MyListProvider>
          </PreferencesProvider>
        </ApiKeyProvider>
      </AuthProvider>
    </BrowserRouter>
  )
}
