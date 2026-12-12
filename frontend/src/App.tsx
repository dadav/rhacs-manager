import { GlobalLoadingBar } from "./components/GlobalLoadingBar";
import {
  Nav,
  NavGroup,
  NavItem,
  NavList,
  Page,
  PageSidebar,
  PageSidebarBody,
  Masthead,
  MastheadBrand,
  MastheadContent,
  MastheadMain,
  MastheadToggle,
  PageToggleButton,
  SkipToContent,
  Spinner,
  PageSection,
  Tooltip,
  Button,
  EmptyState,
  EmptyStateBody,
} from "@patternfly/react-core";
import { BarsIcon, GithubIcon, GlobeIcon, MoonIcon, OutlinedQuestionCircleIcon, SlidersHIcon, SunIcon } from "@patternfly/react-icons";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, Navigate, Route, Routes, useLocation } from "react-router";
import { useAuth } from "./hooks/useAuth";
import { ResponsibilityRules } from './pages/ResponsibilityRules'
import { useScope, buildScopedTo } from "./hooks/useScope";
import { NotificationBell } from "./components/notifications/NotificationBell";
import { LogoutButton } from "./components/LogoutButton";
import { ScopeSelector } from "./components/scope/ScopeSelector";
import { OnboardingModal } from "./components/OnboardingModal";
import { GuidedTour } from "./components/GuidedTour";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { WhatsNewLink } from "./components/WhatsNew";
import { ActivityConsoleDrawer, ActivityConsoleToggle } from "./components/activity/ActivityConsole";

const Dashboard = lazy(() => import("./pages/Dashboard").then(m => ({ default: m.Dashboard })));
const CveList = lazy(() => import("./pages/CveList").then(m => ({ default: m.CveList })));
const CveDetail = lazy(() => import("./pages/CveDetail").then(m => ({ default: m.CveDetail })));
const MyComments = lazy(() => import("./pages/MyComments").then(m => ({ default: m.MyComments })));
const RiskAcceptances = lazy(() => import("./pages/RiskAcceptances").then(m => ({ default: m.RiskAcceptances })));
const RiskAcceptanceDetail = lazy(() => import("./pages/RiskAcceptanceDetail").then(m => ({ default: m.RiskAcceptanceDetail })));
const Priorities = lazy(() => import("./pages/Priorities").then(m => ({ default: m.Priorities })));
const PriorityDetail = lazy(() => import("./pages/PriorityDetail").then(m => ({ default: m.PriorityDetail })));
const Escalations = lazy(() => import("./pages/Escalations").then(m => ({ default: m.Escalations })));
const Settings = lazy(() => import("./pages/Settings").then(m => ({ default: m.Settings })));
const AuditLog = lazy(() => import("./pages/AuditLog").then(m => ({ default: m.AuditLog })));
const Badges = lazy(() => import("./pages/Badges").then(m => ({ default: m.Badges })));
const Remediations = lazy(() => import("./pages/Remediations").then(m => ({ default: m.Remediations })));
const SuppressionRules = lazy(() => import("./pages/SuppressionRules").then(m => ({ default: m.SuppressionRules })));
const ImageDetail = lazy(() => import("./pages/ImageDetail").then(m => ({ default: m.ImageDetail })));
const MySettings = lazy(() => import("./pages/MySettings").then(m => ({ default: m.MySettings })));
const Faq = lazy(() => import("./pages/Faq").then(m => ({ default: m.Faq })));

interface NavEntry {
  to: string;
  labelKey: string;
}

const TEAM_NAV_ITEMS: NavEntry[] = [
  { to: "/dashboard", labelKey: "nav.dashboard" },
  { to: "/vulnerabilities", labelKey: "nav.cves" },
  { to: "/remediations", labelKey: "nav.remediations" },
  { to: "/risk-acceptances", labelKey: "nav.riskAcceptances" },
  { to: "/priorities", labelKey: "nav.priorities" },
  { to: "/escalations", labelKey: "nav.escalations" },
  { to: "/badges", labelKey: "nav.badges" },
  { to: "/suppression-rules", labelKey: "nav.suppressionRules" },
  { to: "/my-comments", labelKey: "nav.myComments" },
];

const SEC_NAV_ITEMS: NavEntry[] = [
  { to: '/responsibility-rules', labelKey: 'ownership.title' },
  { to: "/settings", labelKey: "nav.settings" },
  { to: "/audit-log", labelKey: "nav.auditLog" },
];

// Rendered as the last sidebar group so FAQ is the final item for every role.
const HELP_NAV_ITEMS: NavEntry[] = [
  { to: "/faq", labelKey: "nav.faq" },
];

export function App() {
  const location = useLocation();
  const { user, isLoading, isSecTeam } = useAuth();
  const { scopeSearchString } = useScope();
  const { t, i18n } = useTranslation();
  const [showOnboarding, setShowOnboarding] = useState(false);
  const [runTour, setRunTour] = useState(false);
  const [isSidebarOpen, setIsSidebarOpen] = useState(true);
  // Starts closed on every full page load; intentionally not persisted.
  const [isActivityOpen, setIsActivityOpen] = useState(false);
  const activityToggleRef = useRef<HTMLButtonElement>(null);
  const closeActivityFromPanel = () => {
    setIsActivityOpen(false);
    activityToggleRef.current?.focus();
  };
  const startTour = () => {
    setIsSidebarOpen(true);
    setRunTour(true);
  };
  const [isDark, setIsDark] = useState(
    () => localStorage.getItem("pf-theme") === "dark",
  );

  useEffect(() => {
    document.documentElement.classList.toggle("pf-v6-theme-dark", isDark);
    localStorage.setItem("pf-theme", isDark ? "dark" : "light");
  }, [isDark]);

  const toggleLanguage = () => {
    const next = i18n.language === "de" ? "en" : "de";
    i18n.changeLanguage(next);
  };

  if (isLoading) {
    return (
      <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", minHeight: "100vh", gap: 16 }}>
        <Spinner size="xl" aria-label={t("app.authenticating")} />
        <span style={{ fontSize: 14, color: "var(--pf-t--global--text--color--subtle)" }}>
          {t("app.authenticating")}
        </span>
      </div>
    );
  }

  if (!user) {
    return (
      <PageSection>
        <EmptyState
          headingLevel="h2"
          titleText={t("app.notAuthenticated")}
          variant="lg"
          status="danger"
        >
          <EmptyStateBody>
            {t("app.notAuthenticated")}
          </EmptyStateBody>
        </EmptyState>
      </PageSection>
    );
  }

  const scopedLink = (to: string) => buildScopedTo(to, scopeSearchString);

  const masthead = (
    <Masthead>
      <MastheadMain>
        <MastheadToggle>
          <PageToggleButton
            variant="plain"
            aria-label={t("app.toggleNav")}
            isSidebarOpen={isSidebarOpen}
            onSidebarToggle={() => setIsSidebarOpen((v) => !v)}
          >
            <BarsIcon />
          </PageToggleButton>
        </MastheadToggle>
        <MastheadBrand>
          <Link
            to={scopedLink("/dashboard")}
            style={{
              textDecoration: "none",
              display: "flex",
              alignItems: "center",
              gap: 10,
            }}
          >
            {/* OCP-style product icon: red shield shape */}
            <svg
              width="24"
              height="28"
              viewBox="0 0 24 32"
              fill="none"
              aria-hidden="true"
            >
              <path
                d="M12 0L0 5v10c0 7.5 5.1 14.5 12 16.5C18.9 29.5 24 22.5 24 15V5L12 0z"
                fill="#ee0000"
              />
              <path
                d="M7 14l3 3 7-7"
                stroke="#fff"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            <span
              style={{
                color: "#ffffff",
                fontWeight: 700,
                fontSize: 15,
                letterSpacing: "-0.01em",
              }}
            >
              RHACS CVE Manager
            </span>
          </Link>
        </MastheadBrand>
      </MastheadMain>
      <MastheadContent>
        <div className="app-masthead-actions">
          <span style={{ fontSize: 13, color: "rgba(255,255,255,0.8)" }}>
            <span className="app-masthead-username">{user.display_name}</span>
            {isSecTeam && (
              <Tooltip content={t("app.secTeamRole")} position="bottom">
                <span
                  style={{
                    marginLeft: 6,
                    fontSize: 10,
                    background: "#ee0000",
                    color: "#fff",
                    padding: "1px 6px",
                    borderRadius: 3,
                    fontWeight: 600,
                    letterSpacing: "0.05em",
                    cursor: "default",
                  }}
                >
                  SEC
                </span>
              </Tooltip>
            )}
          </span>
          <Tooltip content={t("app.switchLanguage")} position="bottom">
            <Button
              variant="plain"
              aria-label={t("app.switchLanguage")}
              onClick={toggleLanguage}
              style={{ color: "#e0e0e0", fontWeight: 600, fontSize: 13 }}
            >
              <GlobeIcon style={{ marginRight: 4 }} />
              {i18n.language === "de" ? "DE" : "EN"}
            </Button>
          </Tooltip>
          <Button
            variant="plain"
            aria-label={isDark ? t("app.lightTheme") : t("app.darkTheme")}
            onClick={() => setIsDark((d) => !d)}
            style={{ color: "#e0e0e0" }}
          >
            {isDark ? <SunIcon /> : <MoonIcon />}
          </Button>
          <Tooltip content={t("app.showHelp")} position="bottom">
            <Button
              variant="plain"
              aria-label={t("app.showHelp")}
              onClick={startTour}
              data-tour="help-button"
              style={{ color: "#e0e0e0" }}
            >
              <OutlinedQuestionCircleIcon />
            </Button>
          </Tooltip>
          <ActivityConsoleToggle
            isOpen={isActivityOpen}
            onToggle={() => setIsActivityOpen((open) => !open)}
            buttonRef={activityToggleRef}
          />
          <NotificationBell />
          <Tooltip content={t("app.mySettings")} position="bottom">
            <Link to="/my-settings" aria-label={t("app.mySettings")} style={{ color: "#e0e0e0", display: "inline-flex", padding: "0 8px" }}>
              <SlidersHIcon />
            </Link>
          </Tooltip>
          <LogoutButton />
        </div>
      </MastheadContent>
      <GlobalLoadingBar />
    </Masthead>
  );

  const sidebar = (
    <PageSidebar isSidebarOpen={isSidebarOpen}>
      <PageSidebarBody>
        <div data-tour="scope-selector">
          <ScopeSelector />
        </div>
        <Nav aria-label="Navigation" data-tour="sidebar-nav">
          <NavList>
            <NavGroup title={t("nav.general")}>
              {TEAM_NAV_ITEMS.map((item) => (
                  <NavItem
                    key={item.to}
                    isActive={location.pathname.startsWith(item.to)}
                  >
                    <Link to={scopedLink(item.to)} data-tour={`nav-${item.to.slice(1)}`}>{t(item.labelKey)}</Link>
                  </NavItem>
                ))}
            </NavGroup>
            {isSecTeam && (
              <NavGroup title={t("nav.admin")}>
                {SEC_NAV_ITEMS.map((item) => (
                  <NavItem
                    key={item.to}
                    isActive={location.pathname.startsWith(item.to)}
                  >
                    <Link to={scopedLink(item.to)} data-tour={`nav-${item.to.slice(1)}`}>{t(item.labelKey)}</Link>
                  </NavItem>
                ))}
              </NavGroup>
            )}
            <NavGroup title={t("nav.help")}>
              {HELP_NAV_ITEMS.map((item) => (
                <NavItem
                  key={item.to}
                  isActive={location.pathname.startsWith(item.to)}
                >
                  <Link to={scopedLink(item.to)} data-tour={`nav-${item.to.slice(1)}`}>{t(item.labelKey)}</Link>
                </NavItem>
              ))}
            </NavGroup>
          </NavList>
        </Nav>
      </PageSidebarBody>
      <PageSidebarBody>
        <div
          style={{
            padding: "12px 16px",
            borderTop: "1px solid var(--pf-t--global--border--color--default)",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            fontSize: 12,
          }}
        >
          <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span style={{ opacity: 0.7 }}>v{__APP_VERSION__}</span>
            <WhatsNewLink currentVersion={__APP_VERSION__} />
          </span>
          <a
            href="https://github.com/dadav/rhacs-manager"
            target="_blank"
            rel="noopener noreferrer"
            aria-label="GitHub"
            style={{ color: "inherit", display: "flex", alignItems: "center", opacity: 0.7 }}
          >
            <GithubIcon style={{ fontSize: 20 }} />
          </a>
        </div>
      </PageSidebarBody>
    </PageSidebar>
  );

  return (
    <Page
      masthead={masthead}
      sidebar={sidebar}
      skipToContent={<SkipToContent href="#main-content">{t('app.skipToContent')}</SkipToContent>}
      mainContainerId="main-content"
    >
      <OnboardingModal
        isOpen={!user.onboarding_completed}
        isFirstTime
        onDismiss={startTour}
      />
      <GuidedTour run={runTour} onComplete={() => setRunTour(false)} isSecTeam={isSecTeam} />
      <ActivityConsoleDrawer isOpen={isActivityOpen} onClose={closeActivityFromPanel} userId={user.id}>
      <ErrorBoundary>
        <Suspense fallback={<div style={{ display: "flex", justifyContent: "center", padding: 48 }}><Spinner size="xl" /></div>}>
        <Routes>
          <Route path="/" element={<Navigate to="/dashboard" replace />} />
          <Route path="/dashboard" element={<Dashboard />} />
          <Route path="/vulnerabilities" element={<CveList />} />
          <Route path="/vulnerabilities/:cveId" element={<CveDetail />} />
          <Route path="/images/:imageId" element={<ImageDetail />} />
          <Route path="/remediations" element={<Remediations />} />
          <Route path="/risk-acceptances" element={<RiskAcceptances />} />
          <Route
            path="/risk-acceptances/:id"
            element={<RiskAcceptanceDetail />}
          />
          <Route path="/priorities" element={<Priorities />} />
          <Route path="/priorities/:id" element={<PriorityDetail />} />
          <Route path="/escalations" element={<Escalations />} />
          <Route
            path="/settings"
            element={
              isSecTeam ? <Settings /> : <Navigate to="/dashboard" replace />
            }
          />
          <Route
            path="/audit-log"
            element={
              isSecTeam ? <AuditLog /> : <Navigate to="/dashboard" replace />
            }
          />
          <Route path="/badges" element={<Badges />} />
        <Route path="/suppression-rules" element={<SuppressionRules />} />
        <Route path="/responsibility-rules" element={isSecTeam ? <ResponsibilityRules /> : <Navigate to="/dashboard" replace />} />
          <Route path="/my-comments" element={<MyComments />} />
          <Route path="/my-settings" element={<MySettings />} />
          <Route path="/faq" element={<Faq />} />
          <Route path="*" element={<Navigate to="/dashboard" replace />} />
        </Routes>
        </Suspense>
      </ErrorBoundary>
      </ActivityConsoleDrawer>
    </Page>
  );
}
