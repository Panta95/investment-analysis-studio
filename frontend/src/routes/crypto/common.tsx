import { useState } from "react";

import { cryptoLogoUrl } from "../../api/crypto";
import type { CryptoAssetSummary } from "../../types/crypto";
import { KIND_LABELS } from "./format";

export * from "./format";

/** Il logo scaricato da CoinGecko e servito dall'app; senza, il cerchio con il simbolo. */
export function AssetBadge({ asset, size = 28 }: { asset: Pick<CryptoAssetSummary, "id" | "symbol" | "has_logo">; size?: number }) {
  const [broken, setBroken] = useState(false);
  if (asset.has_logo && !broken) {
    return <img className="asset-logo" src={cryptoLogoUrl(asset.id)} alt="" width={size} height={size} onError={() => setBroken(true)} />;
  }
  return <span className="asset-badge" style={{ width: size, height: size }} aria-hidden="true">{asset.symbol.slice(0, 4)}</span>;
}

export function AssetCell({ asset, sub }: { asset: CryptoAssetSummary; sub?: string }) {
  return <div className="asset-cell">
    <AssetBadge asset={asset} />
    <span><b>{asset.name}</b><span className="sub">{sub ?? `${asset.symbol} · ${KIND_LABELS[asset.kind]}`}</span></span>
  </div>;
}

