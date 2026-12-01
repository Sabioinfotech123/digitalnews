import type { ReactNode } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { useLanguage } from '@/app/providers/LanguageProvider'
import { RequireAdmin } from '@/app/router/RequireAdmin'
import { AdminLayout } from '@/components/layout/AdminLayout'
import { PublicLayout } from '@/components/layout/PublicLayout'
import { AdminBlogCreatePage, AdminBlogEditPage } from '@/pages/admin/AdminBlogFormPage'
import { AdminBlogsPage } from '@/pages/admin/AdminBlogsPage'
import { AdminBreakingNewsPage } from '@/pages/admin/AdminBreakingNewsPage'
import { AdminCategoriesPage } from '@/pages/admin/AdminCategoriesPage'
import { AdminDashboardPage } from '@/pages/admin/AdminDashboardPage'
import { AdminFeedbackPage } from '@/pages/admin/AdminFeedbackPage'
import { AdminLoginPage } from '@/pages/admin/AdminLoginPage'
import { AdminNewsCreatePage, AdminNewsEditPage } from '@/pages/admin/AdminNewsFormPage'
import {
  AdminFeaturedNewsPage,
  AdminLatestNewsPage,
  AdminMoreNewsPage,
  AdminNewsPage,
  AdminTrendingNewsPage,
} from '@/pages/admin/AdminNewsPage'
import { AdminLocalNewsDetailPage } from '@/pages/admin/AdminLocalNewsDetailPage'
import { AdminLocalNewsPage } from '@/pages/admin/AdminLocalNewsPage'
import { AdminVerifiedNewsDetailPage } from '@/pages/admin/AdminVerifiedNewsDetailPage'
import { AdminVerifiedNewsPage } from '@/pages/admin/AdminVerifiedNewsPage'
import { AdminSectionPage } from '@/pages/admin/AdminSectionPage'
import { AdminSettingsPage } from '@/pages/admin/AdminSettingsPage'
import { AdminTagsPage } from '@/pages/admin/AdminTagsPage'
import { AdminUsersPage } from '@/pages/admin/AdminUsersPage'
import {
  AdminShortCreatePage,
  AdminVideoCreatePage,
  AdminVideoEditPage,
} from '@/pages/admin/AdminVideoFormPage'
import { AdminShortsPage } from '@/pages/admin/AdminShortsPage'
import { AdminVideosPage } from '@/pages/admin/AdminVideosPage'
import { AIAssistantPage } from '@/pages/public/AIAssistantPage'
import { BlogDetailPage } from '@/pages/public/BlogDetailPage'
import { BookmarksPage } from '@/pages/public/BookmarksPage'
import { BlogsPage } from '@/pages/public/BlogsPage'
import { CategoryPage } from '@/pages/public/CategoryPage'
import { FeedbackPage } from '@/pages/public/FeedbackPage'
import { HomePage } from '@/pages/public/HomePage'
import { LivePage } from '@/pages/public/LivePage'
import { LoginPage } from '@/pages/public/LoginPage'
import { NewsDetailPage } from '@/pages/public/NewsDetailPage'
import { NewsPage } from '@/pages/public/NewsPage'
import { RegisterPage } from '@/pages/public/RegisterPage'
import { SearchPage } from '@/pages/public/SearchPage'
import { ShortReelsPage } from '@/pages/public/ShortReelsPage'
import { ShortsPage } from '@/pages/public/ShortsPage'
import { VideoDetailPage } from '@/pages/public/VideoDetailPage'
import { VideosPage } from '@/pages/public/VideosPage'

function PublicPage({ children }: { children: ReactNode }) {
  return <PublicLayout>{children}</PublicLayout>
}

function Placeholder({ title }: { title: string }) {
  return (
    <main className="mx-auto max-w-[1200px] px-5 py-8">
      <h1 className="m-0 border-l-4 border-primary pl-3 font-heading text-ink">{title}</h1>
    </main>
  )
}

function AdminModule({
  titleKey,
}: {
  titleKey: 'admin.media' | 'admin.profile'
}) {
  const { t } = useLanguage()
  return <AdminSectionPage title={t(titleKey)} />
}

export function AppRouter() {
  return (
    <Routes>
      <Route path="/" element={<PublicPage><HomePage /></PublicPage>} />
      <Route path="/live" element={<PublicPage><LivePage /></PublicPage>} />
      <Route path="/videos" element={<PublicPage><VideosPage /></PublicPage>} />
      <Route path="/videos/:slug" element={<PublicPage><VideoDetailPage /></PublicPage>} />
      <Route path="/shorts" element={<PublicPage><ShortsPage /></PublicPage>} />
      <Route path="/shorts/watch/:slug" element={<ShortReelsPage />} />
      <Route path="/today-news" element={<PublicPage><Placeholder title="Today News" /></PublicPage>} />
      <Route path="/category/:slug" element={<PublicPage><CategoryPage /></PublicPage>} />
      <Route path="/news" element={<PublicPage><NewsPage /></PublicPage>} />
      <Route path="/news/:slug" element={<PublicPage><NewsDetailPage /></PublicPage>} />
      <Route path="/blogs" element={<PublicPage><BlogsPage /></PublicPage>} />
      <Route path="/blogs/:slug" element={<PublicPage><BlogDetailPage /></PublicPage>} />
      <Route path="/ai-assistant" element={<PublicPage><AIAssistantPage /></PublicPage>} />
      <Route path="/search" element={<PublicPage><SearchPage /></PublicPage>} />
      <Route path="/feedback" element={<PublicPage><FeedbackPage /></PublicPage>} />
      <Route path="/bookmarks" element={<PublicPage><BookmarksPage /></PublicPage>} />
      <Route path="/login" element={<PublicPage><LoginPage /></PublicPage>} />
      <Route path="/register" element={<PublicPage><RegisterPage /></PublicPage>} />

      <Route path="/admin/login" element={<AdminLoginPage />} />
      <Route element={<RequireAdmin />}>
        <Route path="/admin" element={<AdminLayout />}>
          <Route index element={<AdminDashboardPage />} />
          <Route path="news" element={<AdminNewsPage />} />
          <Route path="news/featured" element={<AdminFeaturedNewsPage />} />
          <Route path="news/latest" element={<AdminLatestNewsPage />} />
          <Route path="news/trending" element={<AdminTrendingNewsPage />} />
          <Route path="news/more" element={<AdminMoreNewsPage />} />
          <Route path="news/create" element={<AdminNewsCreatePage />} />
          <Route path="news/create/:newsType" element={<AdminNewsCreatePage />} />
          <Route path="news/:newsType/edit/:id" element={<AdminNewsEditPage />} />
          <Route path="news/edit/:id" element={<AdminNewsEditPage />} />
          <Route path="local-news" element={<AdminLocalNewsPage />} />
          <Route path="local-news/:id" element={<AdminLocalNewsDetailPage />} />
          <Route path="verified-news" element={<AdminVerifiedNewsPage />} />
          <Route path="verified-news/:id" element={<AdminVerifiedNewsDetailPage />} />
          <Route path="blogs" element={<AdminBlogsPage />} />
          <Route path="blogs/create" element={<AdminBlogCreatePage />} />
          <Route path="blogs/edit/:id" element={<AdminBlogEditPage />} />
          <Route path="videos" element={<AdminVideosPage />} />
          <Route path="videos/create" element={<AdminVideoCreatePage />} />
          <Route path="videos/edit/:id" element={<AdminVideoEditPage />} />
          <Route path="shorts" element={<AdminShortsPage />} />
          <Route path="shorts/create" element={<AdminShortCreatePage />} />
          <Route path="shorts/edit/:id" element={<AdminVideoEditPage />} />
          <Route path="breaking-news" element={<AdminBreakingNewsPage />} />
          <Route path="feedback" element={<AdminFeedbackPage />} />
          <Route path="categories" element={<AdminCategoriesPage />} />
          <Route path="tags" element={<AdminTagsPage />} />
          <Route path="media" element={<AdminModule titleKey="admin.media" />} />
          <Route path="users" element={<AdminUsersPage />} />
          <Route path="settings" element={<AdminSettingsPage />} />
          <Route path="profile" element={<AdminModule titleKey="admin.profile" />} />
        </Route>
      </Route>

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
