import type { FormEvent } from "react";
import DefaultCategoryField from "../../components/DefaultCategoryField";
import TextField from "../../components/TextField";
import SidePanel, { PanelFormActions } from "../../components/ui/SidePanel";
import type { InstrumentCardDetail } from "../../types/instrument";
import { EditState, hasFixedYieldTerms, hasMaturity } from "./model";

interface Props {
  edit: EditState;
  patchEdit: (patch: Partial<EditState>) => void;
  card: InstrumentCardDetail;
  loading: boolean;
  onClose: () => void;
  saveEdit: () => Promise<void>;
}

/** Modifica anagrafica nel pannello laterale: la scheda è condivisa, le modifiche valgono per tutti. */
export default function InstrumentEditor({
  edit,
  patchEdit,
  card,
  loading,
  onClose,
  saveEdit
}: Props) {
  function submit(event: FormEvent) {
    event.preventDefault();
    void saveEdit();
  }
  return (
    <SidePanel wide title="Modifica anagrafica" onClose={onClose} focusField>
      <form className="panel-form" onSubmit={submit}>
      <p className="small muted">La scheda è condivisa: le modifiche valgono per tutti gli utenti. "Rileggi" in Anagrafica
        riporta i campi della fonte.</p>
      <fieldset className="plain-fieldset" disabled={loading}>
        <div className="form-grid">
          <TextField
            label="Nome"
            value={edit.name}
            onChange={(name) => patchEdit({ name })}
          />
          {card.instrument_type !== "index" ? (
            <TextField
              label="ISIN"
              value={edit.isin}
              onChange={(isin) => patchEdit({ isin })}
            />
          ) : null}
          <TextField
            label="Ticker"
            value={edit.canonical_symbol}
            onChange={(canonical_symbol) =>
              patchEdit({ canonical_symbol })
            }
          />
          <TextField
            label="Ticker Yahoo"
            value={edit.yahoo_symbol}
            onChange={(yahoo_symbol) => patchEdit({ yahoo_symbol })}
          />
          <TextField
            label="Emittente"
            value={edit.issuer}
            onChange={(issuer) => patchEdit({ issuer })}
          />
          <TextField
            label="Tipo strumento"
            value={edit.quote_type}
            onChange={(quote_type) => patchEdit({ quote_type })}
          />
          <TextField
            label="Asset class"
            value={edit.asset_class}
            onChange={(asset_class) => patchEdit({ asset_class })}
          />
          <DefaultCategoryField
            value={edit.default_category}
            onChange={(default_category) => patchEdit({ default_category })}
          />
          <TextField
            label="Domicilio"
            value={edit.domicile}
            onChange={(domicile) => patchEdit({ domicile })}
          />
          <TextField
            label="Valuta"
            value={edit.currency}
            onChange={(currency) => patchEdit({ currency })}
          />
          <TextField
            label="Exchange"
            value={edit.exchange}
            onChange={(exchange) => patchEdit({ exchange })}
          />
          <TextField
            label="TER (% annuo)"
            value={edit.expense_ratio}
            type="number"
            step="0.001"
            onChange={(expense_ratio) =>
              patchEdit({ expense_ratio })
            }
          />
          <TextField
            label="Distribuzione"
            value={edit.distribution_policy}
            onChange={(distribution_policy) =>
              patchEdit({ distribution_policy })
            }
          />
          {card.instrument_type === "stock" ||
            card.instrument_type === "bond" ||
            card.instrument_type === "certificate" ? (
            <>
              <TextField
                label="Settore"
                value={edit.sector}
                onChange={(sector) => patchEdit({ sector })}
              />
              <TextField
                label="Paese"
                value={edit.country}
                onChange={(country) => patchEdit({ country })}
              />
            </>
          ) : null}
          {/* La scadenza non e' roba solo da obbligazioni: un ETF a scadenza (gli
                  iBonds e simili) liquida e sparisce dai listini esattamente come un BTP
                  rimborsato. Senza questi due campi, dopo la liquidazione la app resta
                  appesa all'ultimo prezzo di borsa -- che non e' il rimborso. */}
          {hasMaturity(card.instrument_type) ? (
            <>
              <TextField
                label="Scadenza"
                value={edit.maturity_date}
                type="date"
                onChange={(maturity_date) =>
                  patchEdit({ maturity_date })
                }
              />
              <TextField
                label={
                  card.instrument_type === "bond"
                    ? "Prezzo di rimborso (vuoto = 100, alla pari)"
                    : card.instrument_type === "certificate"
                      ? "Prezzo di rimborso (quanto ha liquidato: non è 100)"
                      : "Prezzo di rimborso (il NAV di liquidazione)"
                }
                value={edit.redemption_price}
                type="number"
                step="0.0001"
                onChange={(redemption_price) =>
                  patchEdit({ redemption_price })
                }
              />
            </>
          ) : null}
          {hasFixedYieldTerms(card) ? (
            <>
              {/* Una polizza a gestione separata: il valore della quota parte dalla
                      decorrenza e si rivaluta del tasso a ogni anniversario. Vuoto =
                      prezzi a mano. */}
              <TextField
                label="Rendimento fisso (% annuo, vuoto = prezzi a mano)"
                value={edit.fixed_yield}
                type="number"
                step="0.01"
                onChange={(fixed_yield) => patchEdit({ fixed_yield })}
              />
              <TextField
                label="Decorrenza"
                value={edit.issue_date}
                type="date"
                onChange={(issue_date) => patchEdit({ issue_date })}
              />
              <TextField
                label="Valore iniziale della quota (vuoto = 1)"
                value={edit.issue_price}
                type="number"
                step="0.0001"
                onChange={(issue_price) => patchEdit({ issue_price })}
              />
            </>
          ) : null}
          {card.instrument_type === "bond" ? (
            <>
              {/* Un'obbligazione non si compra a pezzi qualsiasi: quota per lotti.
                      Finche' il taglio non e' scritto qui, la app non lo indovina e le
                      quantita' consigliate restano indicative. */}
              <TextField
                label="Taglio minimo (nominale)"
                value={edit.min_lot}
                type="number"
                step="1"
                placeholder="es. 1000 per un BTP"
                onChange={(min_lot) => patchEdit({ min_lot })}
              />
              <TextField
                label="Data di emissione"
                value={edit.issue_date}
                type="date"
                onChange={(issue_date) => patchEdit({ issue_date })}
              />
              <TextField
                label="Prezzo di emissione"
                value={edit.issue_price}
                type="number"
                step="0.001"
                onChange={(issue_price) => patchEdit({ issue_price })}
              />
              <TextField
                label="Cedola annua %"
                value={edit.coupon_rate}
                type="number"
                step="0.01"
                onChange={(coupon_rate) =>
                  patchEdit({ coupon_rate })
                }
              />
              <label className="field-stack">
                <span>Frequenza cedola</span>
                <select
                  value={edit.coupon_frequency}
                  onChange={(event) =>
                    patchEdit({
                      coupon_frequency: event.target
                        .value as EditState["coupon_frequency"],
                    })
                  }
                >
                  <option value="">Non specificata</option>
                  <option value="annual">Annuale</option>
                  <option value="semiannual">Semestrale</option>
                  <option value="quarterly">Trimestrale</option>
                </select>
              </label>
              <label className="field-stack">
                <span>Tipo emittente</span>
                <select
                  value={edit.issuer_type}
                  onChange={(event) =>
                    patchEdit({
                      issuer_type: event.target
                        .value as EditState["issuer_type"],
                    })
                  }
                >
                  <option value="">Non specificato</option>
                  <option value="government">
                    Governativo (aliquota 12,5%)
                  </option>
                  <option value="supranational">
                    Sovranazionale (aliquota 12,5%)
                  </option>
                  <option value="corporate">
                    Corporate (aliquota 26%)
                  </option>
                </select>
              </label>
            </>
          ) : null}
          {card.instrument_type === "certificate" ? (
            <>
              <TextField
                label="Sottostante"
                value={edit.underlying}
                placeholder="es. KOSPI 200 INDEX"
                onChange={(underlying) => patchEdit({ underlying })}
              />
              <TextField
                label="Tipologia"
                value={edit.certificate_type}
                placeholder="es. Express, Equity Protection, Cash Collect"
                onChange={(certificate_type) =>
                  patchEdit({ certificate_type })
                }
              />
              {/* Sotto questa percentuale la protezione del capitale salta: e'
                      il numero che decide come si comporta il titolo, e vuoto non
                      vuol dire "non c'e' barriera" ma "non la sappiamo". */}
              <TextField
                label="Barriera capitale %"
                value={edit.capital_barrier_pct}
                type="number"
                step="0.01"
                onChange={(capital_barrier_pct) =>
                  patchEdit({ capital_barrier_pct })
                }
              />
              <TextField
                label="Valore nominale"
                value={edit.nominal_value}
                type="number"
                step="0.01"
                onChange={(nominal_value) =>
                  patchEdit({ nominal_value })
                }
              />
              <TextField
                label="Strike (valore iniziale)"
                value={edit.strike}
                type="number"
                step="0.0001"
                onChange={(strike) => patchEdit({ strike })}
              />
              <TextField
                label="Lotto minimo (pezzi)"
                value={edit.min_lot}
                type="number"
                step="1"
                placeholder="vuoto = un pezzo"
                onChange={(min_lot) => patchEdit({ min_lot })}
              />
            </>
          ) : null}
          {card.instrument_type === "index" ? (
            <label className="field-stack">
              <span>Total return</span>
              <select
                value={edit.total_return}
                onChange={(event) =>
                  patchEdit({
                    total_return: event.target
                      .value as EditState["total_return"],
                  })
                }
              >
                <option value="unknown">Non specificato</option>
                <option value="true">
                  Total return (dividendi reinvestiti)
                </option>
                <option value="false">
                  Price return (senza dividendi)
                </option>
              </select>
            </label>
          ) : null}
        </div>
        <label className="field-stack compact-field">
          <span>Descrizione (manuale)</span>
          <textarea
            value={edit.description}
            onChange={(event) =>
              patchEdit({ description: event.target.value })
            }
            placeholder="Descrizione libera della scheda"
          />
        </label>
        <label className="field-stack compact-field">
          <span>Note condivise (visibili a tutti)</span>
          <textarea
            value={edit.notes}
            onChange={(event) =>
              patchEdit({ notes: event.target.value })
            }
          />
        </label>
      </fieldset>
      <PanelFormActions submit="Salva anagrafica" disabled={loading} onCancel={onClose} />
      </form>
    </SidePanel>
  );
}
