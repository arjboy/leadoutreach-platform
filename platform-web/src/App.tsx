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
          <Route path="/onboarding" element={<Onboarding />} />
          <Route path="/admin" element={<Navigate to="/admin/plans" replace />} />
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
