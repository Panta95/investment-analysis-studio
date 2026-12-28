const METRICS = [
  {
    name: "Totale",
    formula: "(prezzo finale / prezzo iniziale - 1) x 100",
    meaning:
      "Rendimento complessivo dello strumento nel periodo selezionato. Non annualizza il risultato."
  },
  {
    name: "CAGR",
    formula: "(prezzo finale / prezzo iniziale)^(365,25 / giorni) - 1",
    meaning:
      "Rendimento medio annuo composto. Serve per confrontare periodi di durata diversa."
  },
  {
    name: "Volatilità",
    formula: "deviazione standard dei rendimenti giornalieri x radice(252)",
    meaning:
      "Misura quanto oscillano i rendimenti. Valori più alti indicano maggiore variabilità."
  },
  {
    name: "Max drawdown",
    formula: "minimo di (prezzo / massimo precedente - 1) x 100",
    meaning:
      "Peggior perdita dal massimo precedente nel periodo. È una misura della profondità delle fasi negative."
  },
  {
    name: "Sharpe",
    formula: "(media dei rendimenti giornalieri x 252 - tasso €STR annuo) / (volatilità giornaliera x radice(252))",
    meaning:
      "Rapporto rendimento/rischio al netto del tasso monetario: l’€STR della BCE nello stesso periodo, se importato in Dati e fonti, altrimenti zero. Più alto indica migliore rendimento per unità di volatilità."
  },
  {
    name: "Best rolling",
    formula: "massimo rendimento mobile della finestra scelta",
    meaning:
      "Miglior rendimento osservato su una finestra mobile, per esempio 6 mesi se la finestra è 6 mesi."
  },
  {
    name: "Worst rolling",
    formula: "minimo rendimento mobile della finestra scelta",
    meaning:
      "Peggior rendimento osservato su una finestra mobile. Aiuta a capire quanto può essere negativo un ingresso sfavorevole."
  },
  {
    name: "Rolling positivi",
    formula: "finestre mobili positive / finestre mobili totali x 100",
    meaning:
      "Percentuale di finestre mobili con rendimento sopra zero. Non misura l'intensità, solo la frequenza."
  }
];

const GRAPH_ITEMS = [
  {
    name: "Prezzo normalizzato",
    meaning:
      "Porta tutte le serie a base 100 sulla prima data comune. Se una linea arriva a 150, significa +50% dalla base comune."
  },
  {
    name: "Rolling return",
    meaning:
      "Ogni punto mostra il rendimento della finestra mobile conclusa in quella data. Sopra zero indica una finestra positiva, sotto zero una finestra negativa."
  },
  {
    name: "Istogramma rolling return",
    meaning:
      "Mostra quante osservazioni del rolling return cadono in ciascuna fascia di rendimento. Serve per leggere la distribuzione, non l'ordine temporale."
  },
  {
    name: "Drawdown",
    meaning:
      "Mostra la perdita percentuale rispetto al massimo precedente. Valori più bassi indicano fasi di ribasso più profonde."
  },
  {
    name: "Correlazione",
    meaning:
      "Misura quanto i rendimenti degli strumenti si muovono insieme. 1 indica movimento molto simile, 0 relazione debole, -1 movimento opposto."
  }
];

const LEGEND_ITEMS = [
  {
    label: "Base 100",
    detail:
      "Scala relativa usata per confrontare strumenti con prezzi o valute diverse. Il valore iniziale comune vale 100."
  },
  {
    label: "Linea zero",
    detail:
      "Nei grafici percentuali separa risultati positivi e negativi. Nel rolling return sopra zero la finestra mobile è in guadagno."
  },
  {
    label: "%",
    detail:
      "Indica rendimento o perdita percentuale. Nei drawdown i valori sono normalmente pari o inferiori a zero."
  },
  {
    label: "Cache",
    detail:
      "Archivio locale dei prezzi scaricati. L'analisi legge dalla cache; il refresh prezzi aggiorna i dati dai provider."
  },
  {
    label: "ISIN",
    detail:
      "Identificativo internazionale dello strumento. Usalo per riconoscere la scheda corretta; per ETF e fondi la ricerca online usa Morningstar."
  },
  {
    label: "Ticker",
    detail:
      "Simbolo di quotazione, legato al mercato. La ricerca online per ticker usa Yahoo Finance; controlla anche borsa e valuta."
  }
];

export function ReferenceDefinitions() {
  return <>
    <h4>Parole e simboli</h4>
    <dl>{LEGEND_ITEMS.map(item => <div key={item.label}><dt>{item.label}</dt><dd>{item.detail}</dd></div>)}</dl>
    <h4>Lettura dei grafici</h4>
    <dl>{GRAPH_ITEMS.map(item => <div key={item.name}><dt>{item.name}</dt><dd>{item.meaning}</dd></div>)}</dl>
    <details><summary>Metriche del confronto: significato e formule</summary>
      {METRICS.map(item => <section key={item.name}><h4>{item.name}</h4><p>{item.meaning}</p><p className="guide-formula">{item.formula}</p></section>)}
      <p>Le formule descrivono il confronto di serie disponibili: non sostituiscono il TIR personale, che dipende dai flussi. Prezzi rettificati e dividendi determinano cosa è incluso nella serie.</p>
    </details>
  </>;
}
