import { Link } from "react-router-dom";
import PageSkeleton from "../components/PageSkeleton";
import { useEquivalentChoices } from "../hooks/useEquivalentChoices";
import { RefreshPanel } from "../components/RefreshPanel";
import RegressionPanel from "./real-portfolio/RegressionPanel";
import ValueHistoryPanel from "../components/ValueHistoryPanel";
import { benchmarkKey } from "../lib/benchmarks";
import CouponSuggestions from "./real-portfolio/CouponSuggestions";
import BondPanel from "./real-portfolio/BondPanel";
import PortfolioAllocation from "./real-portfolio/PortfolioAllocation";
import TransactionForm from "./real-portfolio/TransactionForm";
import TransactionHistory from "./real-portfolio/TransactionHistory";
import { useRealPortfolioDetail } from "./real-portfolio/useRealPortfolioDetail";
import PortfolioHead from "./real-portfolio/PortfolioHead";
import { PortfolioBand, PortfolioSummary } from "./real-portfolio/PortfolioSummary";
import PositionsTable from "./real-portfolio/PositionsTable";
import ResultSources from "./real-portfolio/ResultSources";
import ModelPanel from "./real-portfolio/ModelPanel";
import InvestPanel from "./real-portfolio/InvestPanel";
import { useTargetComparison } from "./real-portfolio/useTargetComparison";
import WarnStrip from "../components/ui/WarnStrip";
import Icon from "../components/ui/Icon";
import SidePanel from "../components/ui/SidePanel";

export default function RealPortfolioDetailPage() {
  const equivalentChoices = useEquivalentChoices();
  const {
    portfolio,
    savePortfolioDetails,
    performance,
    error,
    refreshPrices,
    priceRefreshTarget,
    loading,
    refresh,
    holdings,
    refreshHoldings,
    tab,
    setTab,
    couponSuggestions,
    message,
    portfolioId,
    benchmarks,
    fetchHistory,
    saveBenchmark,
    modelOptions,
    modelKey,
    saveModel,
    savePacAmount,
    startTransactionFromPlan,
    startTransactionFor,
    entryOpen,
    setEntryOpen,
    ledgerCard,
    setLedgerCard,
    ignoreCoupon,
    transactionFormRef,
    editingId,
    repeating,
    previewSummary,
    submitTransaction,
    saving,
    form,
    patchForm,
    instrumentOptions,
    fieldErrors,
    isPriced,
    isBond,
    priceLabel,
    totalLabel,
    unitPrice,
    cardCurrency,
    suffix,
    isForeign,
    accruedAutoFill,
    accruedHint,
    isExit,
    applyTaxAmount,
    fxFromCache,
    entryPayload,
    selectedCard,
    entryValid,
    duplicates,
    resetEntry,
    transactions,
    startEdit,
    canDelete,
    removeTransaction,
    composition,
    companiesShown,
    setCompaniesShown
  } = useRealPortfolioDetail();
  const comparison = useTargetComparison(portfolio?.id, [portfolio?.target_model_id, portfolio?.model_portfolio_id, performance]);


  if (!portfolio || !performance) {
    return (
      <main className="workspace-page">
        {error ? (
          <div className="error-banner">{error}</div>
        ) : (
          <PageSkeleton tiles={4} rows={6} />
        )}
      </main>
    );
  }

  // Da investire si propone la liquidità oltre la sua quota nel modello.
  const cash = performance.cash_value ?? performance.account_balance ?? null;
  const cashRow = comparison.data?.cash_included ? comparison.data.rows.find((row) => row.is_cash) : undefined;
  const proposed = Math.max(0, (cash ?? 0) - (cashRow?.target_portfolio_pct != null ? cashRow.target_portfolio_pct / 100 * (comparison.data?.total_market_value ?? 0) : 0));
  const savedBenchmark = benchmarkKey(portfolio.benchmark_card_id, portfolio.benchmark_portfolio_id);
  const refreshBusy = loading || refresh.running || holdings.running;
  const refreshLabel = holdings.running ? "Aggiornamento sottostanti…" : refresh.running
    ? (priceRefreshTarget === "quotes" ? "Aggiornamento prezzi attuali…" : "Aggiornamento prezzi storici…") : null;
  const modelLabel = modelOptions.find((option) => option.key === modelKey)?.label ?? null;
  const startDate = transactions.reduce<string | null>((first, item) => !first || item.trade_date < first ? item.trade_date : first, null);

  return (
    <main className="workspace-page">
      <section className="page-section real-portfolio">
        <PortfolioHead portfolio={portfolio} performance={performance} modelLabel={modelLabel} startDate={startDate}
          tab={tab} onTab={(next) => { setLedgerCard(undefined); setTab(next); }} couponCount={couponSuggestions.length} busy={refreshBusy} refreshLabel={refreshLabel}
          onRefresh={(target, force) => void (target === "holdings" ? refreshHoldings(force) : refreshPrices(target, force))}
          onSaveDetails={savePortfolioDetails} saving={saving} />

        {error ? <div className="error-banner">{error}</div> : null}
        {message ? <div className="status-banner">{message}</div> : null}
        <RefreshPanel state={refresh} variant={priceRefreshTarget}
          onForce={priceRefreshTarget === "history" ? () => void refreshPrices("history", true) : undefined}
          forceDisabled={refreshBusy} />
        <RefreshPanel state={holdings} variant="holdings" onForce={() => void refreshHoldings(true)} forceDisabled={refreshBusy} />
        <WarnStrip items={[...new Set(performance.warnings)]} />

        {tab === "positions" ? <>
          <PortfolioSummary performance={performance} />
          <PositionsTable performance={performance} comparison={comparison.data} transactions={transactions}
            onRegister={startTransactionFor} onShowOperations={(cardId) => { setLedgerCard(cardId); setTab("transactions"); }} />
          {portfolioId && <BondPanel portfolioId={portfolioId} positions={performance.positions} />}
        </> : <PortfolioBand performance={performance} />}

        {tab === "performance" ? <>
          <ValueHistoryPanel
            title="Andamento del portafoglio"
            fetchHistory={fetchHistory}
            benchmarks={benchmarks}
            initialBenchmark={savedBenchmark}
            onBenchmarkChange={saveBenchmark}
            compact
          />
          {portfolioId ? <ResultSources portfolioId={portfolioId} /> : null}
          {portfolioId ? <RegressionPanel key={portfolioId} portfolioId={portfolioId} benchmarks={benchmarks} benchmark={savedBenchmark} /> : null}
        </> : null}

        {tab === "actions" && portfolioId ? <>
          <ModelPanel portfolio={{ id: portfolioId, name: portfolio.name }} comparison={comparison.data} loading={comparison.loading} error={comparison.error} options={modelOptions}
            modelKey={modelKey} saving={saving} onSelect={saveModel} onRetry={comparison.reload} />
          <InvestPanel key={modelKey || "none"} portfolioId={portfolioId} modelKey={modelKey} cash={cash} proposed={proposed}
            pricesAsOf={performance.prices_as_of}
            pacAmount={portfolio.pac_amount ?? null} onPacAmountChange={savePacAmount} onRegister={startTransactionFromPlan}
            choices={equivalentChoices.lists} onChoose={equivalentChoices.choose} />
        </> : null}

        {tab === "transactions" ? <>
          {couponSuggestions.length ? <CouponSuggestions couponSuggestions={couponSuggestions}
            loading={loading} ignoreCoupon={ignoreCoupon} /> : null}
          <TransactionHistory key={ledgerCard ?? "all"} transactions={transactions} loading={loading} portfolioId={portfolioId} startEdit={startEdit}
            saving={saving} canDelete={canDelete} removeTransaction={removeTransaction} initialCardId={ledgerCard}
            actions={<>
              <Link className="button" to={`/portfolios/real/${portfolioId}/imports`}><Icon name="upload" />Importa Excel / PDF</Link>
              <button type="button" className="button button-primary" onClick={() => setEntryOpen(true)}><Icon name="plus" />Nuova operazione</button>
            </>} />
          {entryOpen ? <SidePanel wide title={editingId ? "Modifica operazione" : repeating ? "Ripeti operazione" : "Nuova operazione"}
            onClose={() => setEntryOpen(false)} closeLabel="Chiudi il modulo (la bozza resta)">
            <TransactionForm
              transactionFormRef={transactionFormRef}
              editingId={editingId}
              repeating={repeating}
              previewSummary={previewSummary}
              submitTransaction={submitTransaction}
              saving={saving}
              form={form}
              patchForm={patchForm}
              instrumentOptions={instrumentOptions}
              fieldErrors={fieldErrors}
              isPriced={isPriced}
              isBond={isBond}
              priceLabel={priceLabel}
              totalLabel={totalLabel}
              unitPrice={unitPrice}
              cardCurrency={cardCurrency}
              suffix={suffix}
              isForeign={isForeign}
              accruedAutoFill={accruedAutoFill}
              accruedHint={accruedHint}
              isExit={isExit}
              applyTaxAmount={applyTaxAmount}
              fxFromCache={fxFromCache}
              entryPayload={entryPayload}
              selectedCard={selectedCard}
              entryValid={entryValid}
              duplicates={duplicates}
              loading={loading}
              resetEntry={(keep) => { resetEntry(keep); if (!keep) setEntryOpen(false); }}
            />
          </SidePanel> : null}
        </> : null}

        {tab === "allocation" ? (
          <PortfolioAllocation
            composition={composition}
            cashCurrencies={performance.cash_shared ? [] : performance.cash_currencies ?? []}
            companiesShown={companiesShown}

            setCompaniesShown={setCompaniesShown}
          />
        ) : null}
      </section>
    </main>
  );
}
