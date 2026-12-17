"use strict";

// WGS84 vers UTM zone 29 Nord (EPSG:32629), séries de Krüger d'ordre 4
const UTM29 = (() => {
    const a = 6378137, f = 1 / 298.257223563, k0 = 0.9996, lon0 = -9 * Math.PI / 180;
    const n = f / (2 - f), e = Math.sqrt(f * (2 - f));
    const A = a / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64);
    const alpha = [
        n / 2 - 2 * n ** 2 / 3 + 5 * n ** 3 / 16 + 41 * n ** 4 / 180,
        13 * n ** 2 / 48 - 3 * n ** 3 / 5 + 557 * n ** 4 / 1440,
        61 * n ** 3 / 240 - 103 * n ** 4 / 140,
        49561 * n ** 4 / 161280,
    ];
    return (lat, lon) => {
        const phi = lat * Math.PI / 180, dl = lon * Math.PI / 180 - lon0;
        const s = Math.sin(phi);
        const t = Math.sinh(Math.atanh(s) - e * Math.atanh(e * s));
        const xi = Math.atan2(t, Math.cos(dl));
        const eta = Math.asinh(Math.sin(dl) / Math.hypot(t, Math.cos(dl)));
        let x = eta, y = xi;
        alpha.forEach((c, i) => {
            const j = 2 * (i + 1);
            x += c * Math.cos(j * xi) * Math.sinh(j * eta);
            y += c * Math.sin(j * xi) * Math.cosh(j * eta);
        });
        return [500000 + k0 * A * x, k0 * A * y];
    };
})();

function nombre(valeur, decimales = 2) {
    if (valeur == null) return "–";
    return valeur.toLocaleString("fr-FR", { minimumFractionDigits: decimales, maximumFractionDigits: decimales })
        .replace("-", "−");
}
