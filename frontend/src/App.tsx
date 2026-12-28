import { GuideHelpProvider } from "./guide/GuideHelp";
import { lazy, Suspense } from "react";
import DiagnosticErrorLink from "./components/DiagnosticErrorLink";
import PageSkeleton from "./components/PageSkeleton";
import { Link, Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";

import { FactorWorkspaceProvider } from "./hooks/useFactorWorkspace";
import ErrorBoundary from "./components/ErrorBoundary";
import { ConfirmProvider } from "./components/ConfirmDialog";
import { HistoryProvider, HistoryWorkspace } from "./history/HistoryProvider";
import { HistoryButtons } from "./history/HistoryControls";
import GlobalSearch from "./components/GlobalSearch";
import ReminderBadge from "./components/ReminderBadge";
import PresenceHeartbeat from "./components/PresenceHeartbeat";
import DownloadActivityBar from "./components/DownloadActivityBar";
import UpdateBanner from "./components/UpdateBanner";
import { WhatsNewProvider } from "./components/WhatsNew";
import { ReturnTrailProvider } from "./navigation/ReturnTrail";
import { AuthProvider, useAuth } from "./auth/AuthContext";
import AssistantChip from "./components/AssistantChip";
import { canUseAssistant } from "./lib/assistantAccess";
import ProfileMenu, { ActingStrip } from "./components/ProfileMenu";
import { BrandMark } from "./components/ui/Icon";
import LoginPage from "./routes/LoginPage";
import SetupPage from "./routes/SetupPage";

const AccountDetailPage = lazy(() => import("./routes/AccountDetailPage"));
const AccountPage = lazy(() => import("./routes/AccountPage"));
const AccountsPage = lazy(() => import("./routes/AccountsPage"));
const AnalysisPage = lazy(() => import("./routes/AnalysisPage"));
const FactorDataPage = lazy(() => import("./routes/FactorDataPage"));
const FactorAnalysisPage = lazy(() => import("./routes/FactorAnalysisPage"));
const DocumentationPage = lazy(() => import("./routes/DocumentationPage"));
const GroupDetailPage = lazy(() => import("./routes/GroupDetailPage"));
const GroupsPage = lazy(() => import("./routes/GroupsPage"));
const InstrumentDetailPage = lazy(() => import("./routes/InstrumentDetailPage"));
const InstrumentsPage = lazy(() => import("./routes/InstrumentsPage"));
const InstrumentCreatePage = lazy(() => import("./routes/InstrumentCreatePage"));
const TaxPage = lazy(() => import("./routes/TaxPage"));
const TargetModelPage = lazy(() => import("./routes/TargetModelPage"));
const ModelsPage = lazy(() => import("./routes/ModelsPage"));
const EquivalentsPage = lazy(() => import("./routes/EquivalentsPage"));
const ConstructionPage = lazy(() => import("./routes/ConstructionPage"));
const PortfolioDetailPage = lazy(() => import("./routes/PortfolioDetailPage"));
const PortfoliosPage = lazy(() => import("./routes/PortfoliosPage"));
const PlanPage = lazy(() => import("./routes/PlanPage"));
const BrokerImportPage = lazy(() => import("./routes/BrokerImportPage"));
const RealPortfolioDetailPage = lazy(() => import("./routes/RealPortfolioDetailPage"));
const DiagnosticsPage = lazy(() => import("./routes/DiagnosticsPage"));
const AutomationPage = lazy(() => import("./routes/AutomationPage"));
const UsersPage = lazy(() => import("./routes/UsersPage"));
const WealthOverviewPage = lazy(() => import("./routes/WealthOverviewPage"));
const CryptoOverviewPage = lazy(() => import("./routes/crypto/CryptoOverviewPage"));
const CryptoVenuesPage = lazy(() => import("./routes/crypto/CryptoVenuesPage"));
const CryptoAssetsPage = lazy(() => import("./routes/crypto/CryptoAssetsPage"));
const CryptoChecksPage = lazy(() => import("./routes/crypto/CryptoChecksPage"));
const CryptoOperationsPage = lazy(() => import("./routes/crypto/CryptoOperationsPage"));
const CryptoImportPage = lazy(() => import("./routes/crypto/CryptoImportPage"));
const CryptoTaxPage = lazy(() => import("./routes/crypto/CryptoTaxPage"));
const CryptoTaxYearPage = lazy(() => import("./routes/crypto/CryptoTaxYearPage"));

export default function App() {
  return (
    <AuthProvider>
      <ConfirmProvider>
        <AuthGate />
      </ConfirmProvider>
    </AuthProvider>
  );
}

const WEALTH_PATHS = ["/wealth", "/portfolios", "/groups", "/accounts", "/tax", "/plan"];
const inSection = (pathname: string, bases: string[]) =>
  bases.some((base) => pathname === base || pathname.startsWith(`${base}/`));

/** Le schede della sezione, sotto la testata: linguette sottolineate su una
 *  fascia bianca. "Patrimonio" copre più percorsi e resta evidenziato in tutti. */
function SectionNav({ pathname, actingAs }: { pathname: string; actingAs: boolean }) {
  if (inSection(pathname, WEALTH_PATHS)) {
    return <nav className="section-nav full-bleed app-column" aria-label="Sezioni del patrimonio">
      <NavLink to="/wealth" end>Panoramica</NavLink>
      <NavLink to="/portfolios">Portafogli</NavLink>
      <NavLink to="/accounts">Conti e intermediari</NavLink>
      <NavLink to="/groups">Gruppi</NavLink>
      <NavLink to="/tax">Fiscalità</NavLink>
      {actingAs ? <NavLink to="/plan">Piano</NavLink> : null}
    </nav>;
  }
  if (inSection(pathname, ["/crypto"])) {
    // Fisco: strati e anni dal giro C7; imposta sul valore e chiusura dal C8.
    return <nav className="section-nav full-bleed app-column" aria-label="Sezioni delle cripto">
      <NavLink to="/crypto" end>Panoramica</NavLink>
      <NavLink to="/crypto/venues">Wallet ed exchange</NavLink>
      <NavLink to="/crypto/checks">Verifiche</NavLink>
      <NavLink to="/crypto/assets">Asset e prezzi</NavLink>
      <NavLink to="/crypto/operations">Operazioni</NavLink>
      <NavLink to="/crypto/tax">Fisco</NavLink>
    </nav>;
  }
  if (inSection(pathname, ["/models"])) {
    // "Modelli" resta evidenziato anche nel dettaglio di un modello o di un obiettivo.
    const tab = inSection(pathname, ["/models/equivalents"]) ? "equivalents"
      : inSection(pathname, ["/models/construction"]) ? "construction" : "models";
    const link = (to: string, key: string, label: string) => <Link to={to} className={tab === key ? "active" : undefined}
      aria-current={tab === key ? "page" : undefined}>{label}</Link>;
    return <nav className="section-nav full-bleed app-column" aria-label="Sezioni dei modelli">
      {link("/models", "models", "Modelli")}
      {link("/models/equivalents", "equivalents", "Strumenti equivalenti")}
      {link("/models/construction", "construction", "Laboratorio CMA")}
    </nav>;
  }
  if (inSection(pathname, ["/analysis"])) {
    return <nav className="section-nav full-bleed app-column" aria-label="Sezioni di analisi">
      <NavLink to="/analysis" end>Confronto</NavLink>
      <NavLink to="/analysis/factor-models">Analisi fattoriale</NavLink>
      <NavLink to="/analysis/factors">Dati e fonti</NavLink>
    </nav>;
  }
  return null;
}

function AuthGate() {
  const { user, dataUserId, actingAs, needsSetup, initializing, isAdmin, cryptoEnabled } = useAuth();
  // Rimonta la boundary a ogni cambio pagina: un errore in una rotta non deve
  // restare visibile dopo che l'utente e' andato altrove.
  const location = useLocation();
  const inWealthSection = inSection(location.pathname, WEALTH_PATHS);

  if (initializing) {
    return (
      <div className="app-shell">
        <main className="auth-page">
          <p>Caricamento…</p>
        </main>
      </div>
    );
  }

  if (needsSetup) {
    return (
      <div className="app-shell">
        <SetupPage />
      </div>
    );
  }

  if (!user || !dataUserId) {
    return (
      <div className="app-shell">
        <LoginPage />
      </div>
    );
  }

  return (
    <HistoryProvider key={dataUserId} userId={dataUserId}>
    <GuideHelpProvider>
    <WhatsNewProvider>
    <ReturnTrailProvider key={dataUserId}>
    <div className="app-shell">
      <header className="app-header full-bleed app-column">
        <Link to="/wealth" className="brand" aria-label="Investimenti, vai al Patrimonio">
          <BrandMark />
          <span className="brand-name">Investimenti<small>Analysis studio</small></span>
        </Link>
        <nav className="app-nav" aria-label="Navigazione principale">
          <Link to="/wealth" aria-current={inWealthSection ? "page" : undefined} className={inWealthSection ? "active" : ""}>Patrimonio</Link>
          {cryptoEnabled ? <NavLink to="/crypto">Cripto</NavLink> : null}
          <NavLink to="/instruments">Strumenti</NavLink>
          <NavLink to="/analysis">Analisi</NavLink>
          <NavLink to="/models">Modelli</NavLink>
        </nav>
        <div className="header-tools">
          <GlobalSearch />
          <HistoryButtons />
          {canUseAssistant(user) ? <AssistantChip /> : null}
          <ReminderBadge />
          <PresenceHeartbeat />
          <ProfileMenu />
        </div>
      </header>
      <div className="app-column"><UpdateBanner /><DownloadActivityBar /></div>
      <SectionNav pathname={location.pathname} actingAs={Boolean(actingAs)} />
      <div className="app-column"><ActingStrip /></div>

      <FactorWorkspaceProvider key={dataUserId}>
      {isAdmin && <DiagnosticErrorLink />}
      <HistoryWorkspace>
      <div className="app-column app-main">
      <ErrorBoundary key={`${dataUserId}:${location.pathname}`}>
      <Suspense fallback={<main className="workspace-page" aria-label="Caricamento pagina"><PageSkeleton tiles={4} /></main>}>
      <Routes>
        <Route path="/" element={<Navigate to="/wealth" replace />} />
        <Route path="/analysis" element={<AnalysisPage />} />
        <Route path="/analysis/factors" element={<FactorDataPage />} />
        <Route path="/analysis/factor-models" element={<FactorAnalysisPage />} />
        <Route path="/guide" element={<DocumentationPage />} />
        {isAdmin ? <Route path="/instruments/new" element={<InstrumentCreatePage />} /> : null}
        <Route path="/instruments" element={<InstrumentsPage />} />
        <Route path="/instruments/:cardId" element={<InstrumentDetailPage />} />
        <Route path="/models" element={<ModelsPage />} />
        <Route path="/models/construction" element={<ConstructionPage />} />
        <Route path="/models/equivalents" element={<EquivalentsPage />} />
        <Route path="/models/targets/:targetId" element={<TargetModelPage />} />
        <Route path="/models/:portfolioId" element={<PortfolioDetailPage />} />
        <Route>
          <Route path="/wealth" element={<WealthOverviewPage />} />
          <Route path="/tax" element={<TaxPage />} />
          {actingAs ? <Route path="/plan" element={<PlanPage />} /> : null}
          <Route path="/portfolios" element={<PortfoliosPage />} />
          <Route path="/portfolios/real/:portfolioId/imports" element={<BrokerImportPage />} />
          <Route path="/portfolios/real/:portfolioId" element={<RealPortfolioDetailPage />} />
          <Route path="/groups" element={<GroupsPage />} />
          <Route path="/groups/:groupId" element={<GroupDetailPage />} />
          <Route path="/brokers" element={<Navigate to="/accounts" replace />} />
          <Route path="/accounts" element={<AccountsPage />} />
          <Route path="/accounts/:accountId" element={<AccountDetailPage />} />
        </Route>
        {cryptoEnabled ? <>
          <Route path="/crypto" element={<CryptoOverviewPage />} />
          <Route path="/crypto/venues" element={<CryptoVenuesPage />} />
          <Route path="/crypto/checks" element={<CryptoChecksPage />} />
          <Route path="/crypto/assets" element={<CryptoAssetsPage />} />
          <Route path="/crypto/operations" element={<CryptoOperationsPage />} />
          <Route path="/crypto/operations/import" element={<CryptoImportPage />} />
          <Route path="/crypto/tax" element={<CryptoTaxPage />} />
          <Route path="/crypto/tax/years/:year" element={<CryptoTaxYearPage />} />
        </> : null}
        <Route path="/account" element={<AccountPage />} />
        {isAdmin ? <Route path="/diagnostics" element={<DiagnosticsPage />} /> : null}
        {isAdmin ? <Route path="/automation" element={<AutomationPage />} /> : null}
        {isAdmin ? <Route path="/users" element={<UsersPage />} /> : null}
        <Route path="*" element={<Navigate to="/wealth" replace />} />
      </Routes>
      </Suspense>
      </ErrorBoundary>
      </div>
      </HistoryWorkspace>
      </FactorWorkspaceProvider>
    </div>
    </ReturnTrailProvider>
    </WhatsNewProvider>
    </GuideHelpProvider>
    </HistoryProvider>
  );
}
