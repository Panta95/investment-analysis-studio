import { reportClientEvent } from "../lib/telemetry";
import { Component, ErrorInfo, ReactNode } from "react";

interface Props {
  children: ReactNode;
}

interface State {
  error: Error | null;
}

/**
 * Isola gli errori di rendering di una pagina: senza, un'eccezione in un
 * componente sbianca l'intera SPA. React non offre ancora un equivalente a
 * funzione, quindi resta un class component.
 */
export default class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    reportClientEvent("render", error);
    console.error("Errore di rendering nella pagina:", error, info.componentStack);
  }

  private reset = () => this.setState({ error: null });

  render(): ReactNode {
    if (this.state.error) {
      return (
        <main className="workspace-page">
          <div className="panel-surface error-boundary">
            <h2>Qualcosa è andato storto in questa pagina</h2>
            <p className="muted-paragraph">{this.state.error.message}</p>
            <div className="action-row">
              <button type="button" className="primary-button" onClick={this.reset}>
                Riprova
              </button>
              <button
                type="button"
                className="secondary-button"
                onClick={() => window.location.reload()}
              >
                Ricarica l'app
              </button>
            </div>
          </div>
        </main>
      );
    }
    return this.props.children;
  }
}
