const $ = (id) => document.getElementById(id);
const formulaire = $("form-ndvi");
const bouton = formulaire.querySelector("button");

function interpreter(ndvi) {
    if (ndvi < 0.2) return "Sol nu ou végétation très faible";
    if (ndvi < 0.4) return "Végétation faible";
    if (ndvi <= 0.6) return "Végétation modérée";
    return "Végétation dense";
}

formulaire.onsubmit = async (e) => {
    e.preventDefault();
    // Début ≥ 01/01/2019 et fin ≤ aujourd'hui : attributs min et max du HTML, contrôlés aussi par le serveur
    const donnees = Object.fromEntries(new FormData(formulaire));
    const ecartJours = (new Date(donnees.fin) - new Date(donnees.debut)) / 86400000;
    $("resultat").hidden = true;

    if (ecartJours < 10) {
        $("etat").textContent = "La date de fin doit suivre le début d'au moins 10 jours.";
        return;
    }

    bouton.disabled = true;
    $("etat").innerHTML = '<span class="chargement"></span> Lecture des images Sentinel-2, de 10 secondes à une minute selon la période…';
    try {
        const reponse = await fetch("/api/ndvi", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(donnees),
        });
        const r = await reponse.json();
        if (!reponse.ok) throw new Error(r.error);

        $("valeur").textContent = r.ndvi_moyen.toFixed(3).replace(".", ",");
        $("nb-images").textContent = r.nb_images;
        $("source-ndvi").textContent = `Source : ${r.source}.`;
        $("interpretation").textContent = interpreter(r.ndvi_moyen);
        $("resultat").hidden = false;
        $("etat").textContent = "";
    } catch (err) {
        $("etat").textContent = err.message;
    } finally {
        bouton.disabled = false;
    }
};
