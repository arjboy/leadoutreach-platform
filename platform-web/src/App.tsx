import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { AuthProvider } from "./AuthContext";
import { RequireApp, RequireAdmin } from "./RequireAuth";
import Landing from "./pages/Landing";
import Login from "./pages/Login";
import Signup from "./pages/Signup";
import Home from "./pages/Home";
import Leads from "./pages/Leads";
import LeadDetail from "./pages/LeadDetail";
import Pricing from "./pages/Pricing";
import Onboarding from "./pages/Onboarding";
import AdminPlans from "./pages/admin/AdminPlans";
import AdminPlanEdit from "./pages/admin/AdminPlanEdit";
import { AdminFeatures, AdminMetrics } from "./pages/admin/AdminCatalog";
import { AdminWorkspaces, AdminWorkspaceDetail } from "./pages/admin/AdminWorkspaces";
import AdminAudit from "./pages/admin/AdminAudit";
import { AdminOverview, AdminUsers } from "./pages/admin/AdminOverview";
import Assistant from "./pages/Assistant";
import Outreach from "./pages/Outreach";
import Crm from "./pages/Crm";
import { AnalyticsPage, AttributionPage } from "./pages/Analytics";
import Settings from "./pages/Settings";
import { IntegrationsPage, DesktopPage } from "./pages/InfoPages";
import { ContentPage, MediaPage, SocialPage, AdsPage, CampaignsPage } from "./pages/MarketingPages";
import { WorkflowsPage, WorkflowEditor } from "./pages/Workflows";
import { ForgotPassword, ResetPassword, VerifyEmail } from "./pages/AuthExtras";

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route path="/" element={<Landing />} />
          <Route path="/login" element={<Login />} />
          <Route path="/signup" element={<Signup />} />
          <Route path="/pricing" element={<Pricing />} />
          <Route
            path="/dashboard"
            element={
              <RequireApp>
                <Home />
              </RequireApp>
            }
          />
          <Route
            path="/leads"
            element={
              <RequireApp>
                <Leads />
              </RequireApp>
            }
          />
          <Route
            path="/leads/:id"
            element={
              <RequireApp>
                <LeadDetail />
              </RequireApp>
            }
          />
          <Route path="/assistant" element={<RequireApp><Assistant /></RequireApp>} />
          <Route path="/crm" element={<RequireApp><Crm /></RequireApp>} />
          <Route path="/outreach" element={<RequireApp><Outreach /></RequireApp>} />
          <Route path="/workflows" element={<RequireApp><WorkflowsPage /></RequireApp>} />
          <Route path="/workflows/:id" element={<RequireApp><WorkflowEditor /></RequireApp>} />
          <Route path="/campaigns" element={<RequireApp><CampaignsPage /></RequireApp>} />
          <Route path="/ads" element={<RequireApp><AdsPage /></RequireApp>} />
          <Route path="/social" element={<RequireApp><SocialPage /></RequireApp>} />
          <Route path="/content" element={<RequireApp><ContentPage /></RequireApp>} />
          <Route path="/media" element={<RequireApp><MediaPage /></RequireApp>} />
          <Route path="/analytics" element={<RequireApp><AnalyticsPage /></RequireApp>} />
          <Route path="/attribution" element={<RequireApp><AttributionPage /></RequireApp>} />
          <Route path="/integrations" element={<RequireApp><IntegrationsPage /></RequireApp>} />
          <Route path="/desktop" element={<RequireApp><DesktopPage /></RequireApp>} />
          <Route path="/settings" element={<RequireApp><Settings /></RequireApp>} />
          <Route path="/forgot-password" element={<ForgotPassword />} />
          <Route path="/reset-password" element={<ResetPassword />} />
          <Route path="/verify-email" element={<VerifyEmail />} />
          <Route path="/admin/overview" element={<RequireAdmin><AdminOverview /></RequireAdmin>} />
          <Route path="/admin/users" element={<RequireAdmin><AdminUsers /></RequireAdmin>} />
          <Route path="/onboarding" element={<Onboarding />} />
          <Route path="/admin" element={<Navigate to="/admin/overview" replace />} />
          <Route path="/admin/plans" element={<RequireAdmin><AdminPlans /></RequireAdmin>} />
          <Route path="/admin/plans/:id" element={<RequireAdmin><AdminPlanEdit /></RequireAdmin>} />
          <Route path="/admin/features" element={<RequireAdmin><AdminFeatures /></RequireAdmin>} />
          <Route path="/admin/usage-metrics" element={<RequireAdmin><AdminMetrics /></RequireAdmin>} />
          <Route path="/admin/workspaces" element={<RequireAdmin><AdminWorkspaces /></RequireAdmin>} />
          <Route path="/admin/workspaces/:id" element={<RequireAdmin><AdminWorkspaceDetail /></RequireAdmin>} />
          <Route path="/admin/audit" element={<RequireAdmin><AdminAudit /></RequireAdmin>} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  );
}
