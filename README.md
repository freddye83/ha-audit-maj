# Audit MAJ

Intégration Home Assistant qui, sur demande, liste les mises à jour disponibles et rédige **en français** un rapport de leurs impacts sur ton installation : risques, breaking changes, éléments de ta configuration touchés, redémarrages à prévoir et ordre d'installation conseillé.

**Lecture seule** : l'intégration n'installe, n'ignore et ne modifie jamais rien.

## Fonctionnement

1. **Collecte locale** : toutes les entités `update.*` en attente (Core, OS, Supervisor, add-ons, HACS, firmwares, NAS, hyperviseur…) et leurs notes de version, lues comme le fait la fenêtre de mise à jour de Home Assistant. Quand une app renvoie tout son historique, seules les versions plus récentes que celle installée sont gardées. Pour un projet GitHub dont des versions ont été sautées, les notes de toutes les releases intermédiaires sont lues (API publique de GitHub, sans jeton).
2. **Pré-tri local, sans IA** : signaux de risque (firmwares, versions majeures, add-ons de protocole, suppressions, migrations, sécurité), projets archivés ou plus maintenus, et blocs d'avertissement (`[!WARNING]`, `[!CAUTION]`, `[!IMPORTANT]`) des notes. Les correctifs de sécurité (nombre de CVE), les réglages à vérifier et les redémarrages d'hôte ou d'appareil sont toujours repris dans le rapport. Les MAJ qui portent un de ces signaux, un firmware, un add-on de protocole, une version majeure ou un projet archivé ont un **niveau minimum 🟡**.
3. **Croisement avec ta configuration** : où les entités et les cartes sont utilisées (automatisations, scripts, dashboards), et quelles intégrations ou cartes HACS sont installées mais utilisées nulle part ou pas configurées.
4. **Analyse IA** (le prompt donne aussi les versions installées de Core, Supervisor et OS, le type d'installation HACS, les entités de chaque intégration et un ordre de base) via l'action `ai_task.generate_data`, avec l'entité AI Task de ton choix (Google AI Task, Claude via l'intégration Anthropic, Ollama…). Chaque MAJ est décrite : ce qu'elle apporte, son impact et l'action conseillée.
5. **Vérifications locales transmises à l'IA** : les exigences de version des notes (« requires Supervisor 2026.07.1 ») sont comparées aux versions installées, et pour Home Assistant Core, les changements qui touchent les intégrations que tu utilises (repérés par leurs balises « [domaine docs] ») sont listés pour être détaillés un par un.
6. **Contrôle local de la réponse** : une MAJ classée 🟢 par l'IA malgré un niveau minimum 🟡 est reclassée, avec la raison, les MAJ oubliées par l'IA sont listées, et les migrations ou fusions annoncées sont ajoutées dans « ⚠️ À savoir » avec l'extrait des notes.
7. **Rapport** : sections ⚠️ À savoir, 🔴 Prudence, 🟡 À surveiller, 🟢 Sans risque notable (avec ce que chaque MAJ apporte), ordre conseillé (sauvegarde complète et NVM Z-Wave, add-ons de protocole avant les firmwares, un seul redémarrage après les intégrations HACS, hôtes externes en dernier), points relevés automatiquement, redémarrages à prévoir, notes non lues.

Si l'IA ne répond pas (quota, surcharge), trois tentatives sont faites, puis un rapport est produit à partir du seul pré-tri local.

## Installation

Via HACS : *Dépôts personnalisés* → `https://github.com/freddye83/ha-audit-maj`, catégorie *Intégration*. Ou copier `custom_components/audit_maj` dans ton dossier `config/custom_components`.

Redémarre Home Assistant, puis *Paramètres → Appareils et services → Ajouter une intégration → Audit MAJ*.

Prérequis : Home Assistant 2025.8 ou plus récent, avec au moins une entité AI Task.

## Options

| Option | Effet |
| --- | --- |
| Entité AI Task | L'IA qui rédige le rapport. |
| Catégories | Système, add-ons, HACS, firmwares, autres. |
| Profondeur | *Rapide* : versions seules. *Détaillée* : notes de version et croisement avec la configuration. |
| Notification | Affiche le rapport dans les notifications de Home Assistant. |

## Utilisation

- **Bouton** `button.audit_maj_lancer_l_audit` : lance un audit.
- **Capteur** `sensor.audit_maj_maj_a_verifier` : nombre de MAJ à vérifier ; le rapport est dans l'attribut `report`.
- **Action** `audit_maj.analyser` : renvoie le rapport et le détail par MAJ.

```yaml
action: audit_maj.analyser
data:
  categories: [hacs, addons]
response_variable: audit
```

Carte Markdown pour un dashboard :

```yaml
type: markdown
content: "{{ state_attr('sensor.audit_maj_maj_a_verifier', 'report') }}"
```

Pour Assist, crée un script qui appelle l'action et renvoie `audit.report`, puis expose ce script à Assist.

## Statut de l'audit

Le capteur « Statut de l'audit » vaut `ok` (rapport écrit par l'IA), `ai_failed` (IA injoignable : rapport local de repli) ou `error` (l'audit a échoué). Ses attributs donnent la raison, l'heure du dernier lancement et celle du dernier succès. Il sert par exemple à relancer l'audit depuis une automatisation quand il n'est pas `ok`. Le titre du rapport donne la date et l'heure de l'audit. Un échec (IA injoignable ou erreur) crée sa propre notification « Audit des MAJ : … » : le dernier rapport réussi reste affiché, et la notification d'échec disparaît au prochain audit réussi.

## Données envoyées à l'IA

Noms et versions des MAJ, extraits de leurs notes de version, et identifiants des entités, automatisations, scripts ou dashboards concernés. Jamais d'état de capteur, de position, de mot de passe ni de jeton. Le téléchargement des diagnostics de l'intégration montre exactement le texte envoyé lors du dernier audit.

Avec l'offre gratuite de Google AI, Google peut utiliser les données envoyées pour améliorer ses modèles.

## Limites connues (v0.5)

- Pour le Core, seules les notes de la release elle-même sont lues : les breaking changes détaillés du billet de blog mensuel ne sont pas encore récupérés.
- Les MAJ hors Home Assistant (Synology, Proxmox) n'ont souvent pas de notes : le rapport le signale.
- Une carte est cherchée dans les dashboards d'après le nom de son dépôt : une carte au nom très différent peut être signalée à tort comme non utilisée. Les automatisations écrites en YAML sont bien prises en compte, mais pas les modèles Jinja qui construisent un nom d'entité.
- La lecture des releases GitHub intermédiaires est limitée par GitHub à 60 requêtes par heure sans jeton : au-delà, seules les notes fournies par Home Assistant sont lues.
- L'action est réservée aux administrateurs, car elle lit toute la configuration.
