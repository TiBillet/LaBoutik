# CHANGELOG — LaBoutik

Journal des changements notables. Le plus récent en haut.
/ Notable changes log. Most recent on top.

---

## 4. Correction de l'historique des ventes : virement bancaire dans le ticket Z et remplacement d'articles / Sales history correction: bank transfer in ticket Z and article replacement

**Date :** 2026-11-26

**Quoi / What :** Deux outils pour corriger une soirée mal saisie en caisse.
1. Le ticket Z compte désormais les ventes payées par **virement bancaire** dans le
   chiffre d'affaires. Une ligne négative en virement fait donc baisser le CA, sans
   toucher aux totaux espèces et CB.
2. Nouvelle commande `remplacer_articles_vendus` : sur un créneau, elle liste les
   articles vendus et demande par quoi remplacer chacun (ex : « Frites -> Repas »).
   Elle crée l'article cible s'il n'existe pas. Seul le champ `article` des lignes
   change : prix, quantités, catégories et taux de TVA restent identiques.
/ 1. Ticket Z now counts bank-transfer sales in turnover, so a negative transfer line
lowers turnover without changing cash and card totals. 2. New `remplacer_articles_vendus`
command: lists the articles sold in a time window and replaces them one by one,
creating the target article if needed. Only the `article` field changes.

**Pourquoi / Why :** Des bénévoles ont composé des prix avec des articles génériques
(2 frites + 1 thé pour un repas à 10 €). Les rapports par article étaient faux. La
recette devait aussi être reversée par virement à une autre structure.
/ Volunteers built prices out of generic articles, so per-article reports were wrong,
and the revenue had to be handed over to another organisation by bank transfer.

### Fichiers modifiés / Modified files
| Fichier / File | Changement / Change |
|---|---|
| `administration/ticketZ.py` | `MoyenPaiement.TRANSFER` ajouté à `moyens_de_paiement_euro()`. Les gabarits `ticketZ_simple.html`, `rapport_complet.html` et le ticket imprimé parcourent les dictionnaires : la ligne « Virement bancaire » apparaît sans changer de gabarit |
| `administration/management/commands/remplacer_articles_vendus.py` | **Nouveau.** Remplacement interactif avec `queryset.update()` (jamais `.save()`, qui relancerait fidélité, cashback et impression). Dates lues dans le fuseau du lieu (`Configuration.fuseau_horaire`). Détail par prix dans la liste de départ. Un article créé reçoit la catégorie de l'article d'origine ; le récapitulatif prévient si des lignes ont une autre catégorie que la cible. Dans la transaction, chaque remplacement doit modifier exactement les lignes prévues, sinon tout est annulé |
| `administration/tests_correction_ventes.py` | **Nouveau.** 4 tests sans Fedow : ligne négative en virement, remplacement avec création unique de l'article (et sa catégorie), date sans fuseau lue dans le fuseau du lieu, annulation sans « oui » |

### Migration
- **Migration nécessaire / Migration required :** Non / No. Le moyen de paiement
  « Virement bancaire » existe déjà (créé par `APIcashless/migrations/0252`).

### Non modifié / Not changed
- Le ticket Z V4 (« Rapport V2 beta », `ticketZ_V4.py` et `V2.html`) ne compte pas le
  virement : ses colonnes sont codées en dur. Il n'est ni stocké ni envoyé par mail.
  Il range aussi les lignes d'après la catégorie **actuelle de l'article**, pas celle
  de la ligne.

### Effet sur les autres instances / Effect on other instances
- Les ventes Lespass de méthode `VENTE` payées par virement (via `SaleFromLespass`)
  entrent désormais dans « ventes par moyen de paiement ». Un Reload d'une ancienne
  clôture peut donc différer de la version archivée. Le versement « Stripe TiBillet
  transfert », les billets et les adhésions ne changent pas.
- Pour vérifier une instance :
  `ArticleVendu.objects.filter(moyen_paiement__categorie='TR').count()`

### Limites de la commande / Command limits
- Le remplacement vaut pour **toutes** les lignes d'un article dans le créneau. Si de
  vraies frites ont aussi été vendues, elles deviennent aussi « Repas ». Seul `--pos`
  permet de filtrer.
- Les prix ne sont pas regroupés : « 2 Frites à 4 € + 1 Thé à 2 € » devient
  « Repas (4.00) ×2 » et « Repas (2.00) ×1 », dans les catégories d'origine.
/ Replacement applies to every line of an article in the window; prices are not merged.

---

## Comment tester (à la main) / Manual test

### Procédure complète sur une soirée
1. **Dump de la base** avant toute chose.
2. Remplacer les articles (heures **du lieu**) :
   `python manage.py remplacer_articles_vendus --debut 2026-11-22T18:00 --fin 2026-11-23T04:00`
   (option `--pos "Bar"` pour un seul point de vente). Lire le détail par prix,
   répondre pour chaque article, relire le récapitulatif et ses avertissements de
   catégorie, taper `oui`.
3. Ajouter la ligne négative dans `manage.py shell`, car l'admin interdit l'ajout de
   ventes. Contraintes :
   - l'article est de méthode `VENTE`, sinon il est hors du chiffre d'affaires ;
   - l'article **porte une catégorie** sans taux de TVA. Le pre_save copie la
     catégorie de l'article sur la ligne, et `_quantite_vendus()` ignore les lignes
     sans catégorie : le total TTC ne baisserait pas ;
   - `commande` est obligatoire (pas de valeur par défaut) ;
   - la date est dans le **fuseau du lieu**, et dans le créneau de la soirée ;
   - l'article n'a pas d'impression directe (`direct_to_printer`), sinon un ticket sort.
   ```python
   from uuid import uuid4
   from decimal import Decimal
   from datetime import datetime
   import pytz
   from APIcashless.models import ArticleVendu, Articles, Categorie, Configuration, MoyenPaiement, PointDeVente

   fuseau_du_lieu = pytz.timezone(Configuration.get_solo().fuseau_horaire)
   categorie_reversement, created = Categorie.objects.get_or_create(name="Reversement")
   article_reversement, created = Articles.objects.get_or_create(
       name="Reversement structure X", methode_choices=Articles.VENTE,
       defaults={"prix": 0, "categorie": categorie_reversement})
   ArticleVendu.objects.create(
       article=article_reversement, prix=Decimal("-1234.50"), qty=1, tva=0,
       moyen_paiement=MoyenPaiement.objects.get(categorie=MoyenPaiement.TRANSFER),
       pos=PointDeVente.objects.get(name="Bar"), commande=uuid4(),
       date_time=fuseau_du_lieu.localize(datetime(2026, 11, 23, 3, 59)),
       comment="Reversement de la recette de la soirée à la structure X")
   ```
4. Dans l'admin, **Clôtures de caisse**, cliquer « -> Reload » sur chaque clôture
   listée à la fin de la commande. L'ordre n'a pas d'importance : chaque clôture est
   recalculée depuis les ventes. Il faut seulement le faire **après** les étapes 2 et 3.
   - Le Reload supprime la clôture avant de la recalculer, hors transaction. Si le
     recalcul échoue, la clôture est perdue : d'où le dump de l'étape 1.
   - Chaque recalcul renvoie le mail à `compta_email`. Ce mail peut partir avant que la
     monnaie dormante d'origine soit remise dans la clôture : la dormante du mail peut
     différer de celle affichée dans l'admin.

### Vérifications attendues
- Le rapport n'affiche plus les articles génériques, mais les articles cibles.
- « Total des ventes par moyen de paiement » affiche une ligne « Virement bancaire »
  négative. Le total TTC baisse du même montant.
- Les totaux espèces, CB et le fond de caisse sont identiques à avant.

### Tests automatiques
`docker exec laboutik_django poetry run python manage.py test administration.tests_correction_ventes`

---

## 3. Borne kiosk TPE : plus jamais d'écran « Annulé » sans annulation réelle / Kiosk terminal: no "canceled" screen without a real cancellation

**Date :** 2026-07-22

**Quoi / What :** Quand la surveillance d'un paiement TPE se terminait sans succès ni
annulation — délai de 120 s dépassé, ou Stripe injoignable — la borne affichait
« Annulé » alors que **rien n'était annulé chez Stripe**. Le lecteur WisePOS restait
armé. La tâche annule désormais réellement l'action du lecteur **et** l'intention de
paiement, relit le statut chez Stripe, et choisit l'écran d'après ce statut : une carte
présentée juste avant l'annulation affiche donc un vrai succès.
/ When payment polling ended without a terminal status (120 s timeout, or Stripe
unreachable), the kiosk showed "canceled" while nothing was actually canceled on
Stripe — the reader stayed armed. The task now really cancels the reader action and
the payment intent, re-reads the status, and picks the screen from it.

**Pourquoi / Why :** Le lecteur resté armé accepte encore une carte. Le paiement était
alors encaissé par Stripe et la carte créditée par Fedow (via son webhook), **derrière
un écran affichant « Annulé »**. Trois conséquences sur le terrain : l'usager croit
avoir échoué et recharge une seconde fois ; le client **suivant** peut taper sa carte
et créditer celle du précédent ; et tant que `cancel_action` n'est pas appelé, le
lecteur refuse la transaction d'après — borne bloquée jusqu'à intervention.
/ An armed reader still charges a late tap: money taken and card credited behind a
"canceled" screen, double top-ups, the next customer crediting the previous one's
card, and a reader stuck until someone intervenes.

### Fichiers modifiés / Modified files
| Fichier / File | Changement / Change |
|---|---|
| `htmxview/tasks.py` | Nouvelle fonction `cancel_payment_on_stripe()` : annule l'action du lecteur **et** l'intention de paiement, puis relit le statut réel (persisté en base par `get_from_stripe()`). Appelée par **tous** les chemins de sortie non nominaux — c'est l'invariant : aucun écran « Annulé » ne part sans annulation tentée |
| `htmxview/tasks.py` | L'écran final est choisi d'après le statut lu chez Stripe, jamais d'après la raison de sortie de boucle. `success.html` si le paiement a abouti pendant l'annulation |
| `htmxview/tasks.py` | L'appel Stripe est protégé **itération par itération** (`MAX_CONSECUTIVE_STRIPE_ERRORS = 5`). Une coupure réseau d'une seconde ne fait plus sortir de la boucle en sautant l'envoi de l'écran final — cas courant sur le réseau d'un festival |
| `htmxview/tasks.py` | Le `except` global pousse un écran final au lieu de retourner en silence, et passe à `logger.exception` pour conserver la stacktrace côté Sentry |
| `htmxview/tasks.py` | Docstring de `poll_payment_intent_status` réécrite : l'ancienne annonçait un arrêt sur `REQUIRES_PAYMENT_METHOD` que le code n'a jamais fait |
| `htmxview/consumers.py` | Le rejeu d'état lit avec `filter().first()` : `payment_intent_stripe_id` n'est ni `unique` ni indexé, et un `MultipleObjectsReturned` levé **après** `accept()` envoyait la borne en boucle de reconnexion |
| `htmxview/consumers.py` | `ChatConsumer` et `HtmxConsumer` ferment le socket au lieu de lever, comme `PrintConsumer` et `TerminalConsumer` |
| `APIcashless/tests.py` | Quatre blocs d'assertions avaient été enveloppés dans `try: … except: ipdb.set_trace()`. Un `except` nu avale l'`AssertionError` : ces tests passaient au vert quoi qu'il arrive. Retour au motif du projet — `if <anomalie>: set_trace()` **puis** l'assertion, qui survit |
| `htmxview/tests.py` | **Nouveau.** Trois tests de `cancel_payment_on_stripe()` contre un lecteur **simulé** Stripe (`simulated_wisepos_e`), sans matériel. Ignorés (`skipUnless`) si `STRIPE_TEST_API_KEY` est absent ou n'est pas une clé `sk_test_` |

### Migration
- **Migration nécessaire / Migration required :** Non / No

### Vérification faite / Verification performed
La séquence d'annulation a été **exécutée contre l'API Stripe de test** avec un lecteur
simulé. Résultats :
- Après `process_payment_intent` sans carte présentée, le lecteur reste
  `action.status = in_progress` : **le bug d'origine est reproduit**, le lecteur restait
  bien armé derrière l'écran « Annulé ».
- Après la séquence du correctif : lecteur au repos, PaymentIntent `canceled`.
- Carte présentée juste avant l'annulation : Stripe **refuse** l'annulation
  (`InvalidRequestError … status of succeeded`), le statut relu vaut `succeeded`, et
  c'est bien `success.html` qui est choisi. C'est pourquoi les deux annulations sont
  isolées chacune dans leur `try` et le statut relu **après**.
/ The cancellation sequence was run against the Stripe test API with a simulated
reader; the original bug (reader left armed) was reproduced, and both fixed paths
verified.

### Dette laissée en place / Known debt left as is
- Les assertions fédération Fedow commentées dans `APIcashless/tests.py`
  (`len(get_accepted_assets) == 9`, `assertIn('BDG', cats)`, bloc badgeuse/adhésions
  en `"""`) sont **conservées telles quelles** : elles dépendent du contrat
  Fedow/Lespass, c'est au mainteneur de trancher la valeur attendue.
- `APIcashless/tests.py` porte un `ipdb.set_trace()` **inconditionnel** en fin de
  `CashlessTest` (« TOUT PASSE ! On mets un ipdb pour s'amuser »). Il vient de `main`,
  pas de cette branche, mais il fige la suite en exécution non interactive.
- Aucun test automatique ne couvre encore la branche timeout ni le rejeu d'état WS.
- `start_celery.sh` lance le worker sans `--concurrency` ni queue dédiée : chaque
  paiement kiosk monopolise un process pendant jusqu'à 120 s de `time.sleep`, sur la
  même file que l'impression de tickets. Saturation ⇒ `views.py` renvoie un 500 alors
  que le lecteur est **déjà armé**. À traiter dans un chantier séparé.

---

## Comment tester (à la main) / Manual test

### Test 1 — le timeout annule vraiment (le cas critique)
1. Sur la borne kiosk, lancer une recharge (par ex. 10 €) vers le TPE WisePOS.
2. **Ne rien faire** : ne pas présenter de carte, laisser passer les 120 s.
3. Attendu à l'écran de la borne : « Annulé ».
4. **Attendu sur le TPE : il est revenu au repos**, il n'affiche plus « présentez
   votre carte ». C'est le point à vérifier en priorité.
5. Présenter une carte bancaire sur le TPE : **rien ne doit être débité**.
6. Dans le dashboard Stripe, le PaymentIntent doit être en `canceled`.
7. Dans les logs : `Fin de polling sans statut terminal … -- annulation Stripe`.

### Test 2 — paiement juste avant le timeout : c'est le succès qui gagne
1. Lancer une recharge, attendre ~115 s, **puis** présenter la carte.
2. Attendu : la borne affiche **« Réussite »**, jamais « Annulé », et la carte
   cashless est bien créditée.
3. Ce test vérifie que l'écran est choisi d'après Stripe et non d'après la sortie de
   boucle. Le rejouer plusieurs fois : c'est une course, elle doit toujours tomber du
   bon côté.

### Test 3 — coupure réseau brève pendant le polling
1. Lancer une recharge, puis couper l'accès Internet du serveur ~3 s, le rétablir.
2. Attendu : le paiement se poursuit normalement, l'écran ne se fige pas.
3. Logs attendus : `erreur Stripe 1/5`, `2/5`… puis reprise du polling normal.

### Test 4 — coupure réseau de la borne (rejeu d'état)
1. Lancer une recharge, présenter la carte, et **couper le wifi de la borne**
   immédiatement après validation.
2. Rétablir le wifi au bout de ~30 s.
3. Attendu : à la reconnexion du websocket, la borne affiche l'écran final
   (« Réussite ») au lieu de rester sur le spinner.
4. Logs attendus : `Rejeu d'etat WS pour <payment_intent_id> -> kiosk/success.html`.

### Test 5 — bouton ANNULER (non-régression)
1. Lancer une recharge, cliquer sur **❌ ANNULER**.
2. Attendu : TPE au repos, écran « Annulé », PaymentIntent `canceled` chez Stripe.

### Vérif DB — aucun paiement ne doit rester bloqué en cours
```python
from APIcashless.models import PaymentsIntent
from django.utils import timezone
from datetime import timedelta
# Intentions non terminales de plus de 5 minutes : il ne devrait plus y en avoir.
bloquees = PaymentsIntent.objects.filter(
    datetime__lt=timezone.now() - timedelta(minutes=5),
).exclude(status__in=[PaymentsIntent.SUCCEEDED, PaymentsIntent.CANCELED])
for p in bloquees:
    print(p.pk, p.status, p.datetime, p.amount)
```

---

## 2. Adhésions : carte primaire refusée par Fedow / Memberships: primary card rejected by Fedow

**Date :** 2026-07-22

**Quoi / What :** L'encaissement d'une adhésion envoyait à Fedow
`responsable.CarteCashless_Membre.first()` — c'est-à-dire **une carte quelconque
du membre responsable**, sans aucun filtre sur son statut primaire et sans ordre
défini (`CarteCashless` n'a pas de `Meta.ordering`). L'adhésion utilise désormais
`self.primary_card_fisrtTagId`, la carte primaire de la caisse, comme toutes les
autres ventes. Même correction pour la badgeuse, qui passe maintenant par
`CarteMaitresse`.
/ Membership checkout used to send Fedow any card belonging to the responsible
member, with no primary filter and no defined ordering. It now sends the till's
primary card, like every other sale. Same fix for the badge path.

**Pourquoi / Why :** Fedow exige une carte déclarée primaire **pour ce lieu**.
Dès qu'un responsable porte plusieurs cartes (sa carte de gérant plus une carte
personnelle), PostgreSQL pouvait rendre la mauvaise et l'adhésion échouait avec
`{'primary_card_fisrtTagId': 'Carte primaire non valide'}` — de façon
intermittente, alors que la caisse s'ouvrait normalement et que les ventes
classiques passaient. Cas terrain constaté : un responsable avec deux cartes,
dont la première rendue n'était pas la carte maîtresse.

### Fichiers modifiés / Modified files
| Fichier / File | Changement / Change |
|---|---|
| `webview/views.py` | `methode_AD` : envoie `self.primary_card_fisrtTagId` au lieu d'une carte quelconque du responsable. Supprime aussi un `AttributeError` latent quand le responsable n'a aucune carte |
| `fedow_connect/fedow_api.py` | `NFCCard.badge` : carte primaire résolue via `CarteMaitresse` |
| `webview/views.py` | `valider_carte_maitresse` : la révocation d'une `CarteMaitresse` locale et la cause réelle des échecs (Fedow injoignable, clé refusée, carte inconnue) sont désormais tracées — elles étaient toutes avalées sous « Carte non primaire » sans aucun log |
| `fedow_connect/fedow_api.py` | `Subscription.create_sub` lève désormais au lieu de renvoyer un code HTTP ou un dictionnaire d'erreurs. L'appelant attend une transaction : ces retours dégradés le faisaient planter plus loin sur `'int' object is not subscriptable`, message sans rapport avec la cause. Le refus de carte primaire remonte maintenant « Carte primaire non valide », comme `refill_wallet` le faisait déjà |
| `webview/views.py` | `methode_AD` : le `except` laisse passer les `NotAcceptable` déjà explicites au lieu de les écraser par « Erreur fédération ». Les deux messages génériques passent sous `_()` |
| `fedow_connect/fedow_api.py` | Les 8 `NotAcceptable(code=…)` du fichier passent le code HTTP en chaîne (`create_sub`, `refill_wallet`, `to_place`). DRF attend une chaîne pour `code` ; un entier n'avait pas d'effet sur le statut HTTP renvoyé, mais faussait `exc.get_codes()`. Correction de type, sans changement de comportement |

### Migration
- **Migration nécessaire / Migration required :** Non / No

---

## Comment tester (à la main) / Manual test

### Test 1 — l'adhésion qui échouait
1. Prendre un responsable qui porte **deux** cartes, dont une seule est carte primaire.
2. Ouvrir la caisse avec la carte primaire, sélectionner ce responsable.
3. Vendre une adhésion sur une carte client vierge.
4. Attendu : l'adhésion passe. Dans les logs Fedow, plus de
   `validate_primary_card_fisrtTagId`.

### Test 1 bis — le message d'erreur est parlant
1. Prendre une carte **non** primaire et forcer son envoi comme carte primaire
   (ou retirer le statut primaire côté Fedow de la carte de la caisse).
2. Vendre une adhésion.
3. Attendu à l'écran : **« Carte primaire non valide »**, et non plus
   « Erreur fédération. Notez la transaction et contactez un administrateur ».
4. Attendu dans les logs : le dictionnaire d'erreur Fedow réel, et **plus** de
   `'int' object is not subscriptable`.

### Test 2 — la carte primaire révoquée côté Fedow
1. Retirer le statut primaire d'une carte côté Fedow (admin, ou `card/set_primary`
   avec `delete`).
2. Tenter d'ouvrir la caisse avec cette carte.
3. Attendu : refus, la `CarteMaitresse` locale est supprimée, et le log affiche
   `Carte <tag> non primaire chez Fedow : suppression de la CarteMaitresse locale.`

### Test 3 — Fedow injoignable
1. Arrêter Fedow, tenter d'ouvrir la caisse.
2. Attendu : message « Carte non primaire » à l'écran (inchangé), **mais** le log
   serveur porte maintenant `valider_carte_maitresse <tag> : ConnectionError - ...`.

### Vérif DB — repérer les responsables à risque
```python
from APIcashless.models import Membre, CarteMaitresse
for m in Membre.objects.filter(CarteCashless_Membre__isnull=False).distinct():
    cartes = list(m.CarteCashless_Membre.all())
    if len(cartes) > 1:
        maitresses = set(CarteMaitresse.objects.filter(carte__membre=m).values_list('carte__tag_id', flat=True))
        print(m, cartes[0].tag_id, cartes[0].tag_id in maitresses)
```

---

## 1. Popup de retour de transaction responsive / Responsive transaction return popup

**Date :** 2026-06-21
**Issue :** [#104](https://github.com/TiBillet/LaBoutik/issues/104)

**Quoi / What :** Refonte de l'affichage du popup affiché après une transaction
(vente, recharge, lecture de carte) sur le point de vente. Le portefeuille de la
carte passe d'une suite de grosses pastilles empilées à une seule carte dense
(en-tête + lignes `nom ··· valeur` séparées par de fins traits). Le total devient
l'élément dominant, les montants ne se coupent plus (valeur + symbole insécables),
les boutons TICKET et RETOUR sont regroupés dans une zone ancrée en bas, toujours
visible. En paysage court (Sunmi D3 mini), le contenu passe en 2 colonnes (infos
à gauche, adhésions à droite).
/ Redesign of the post-transaction popup (sale, top-up, card check) on the POS.
The card wallet goes from a stack of large pills to a single dense card (header +
`name ··· value` rows separated by hairlines). The total becomes the dominant
element, amounts no longer wrap (value + symbol kept together), and the TICKET and
RETURN buttons are grouped in a bottom-anchored, always-visible zone. In short
landscape (Sunmi D3 mini), the body splits into 2 columns (infos left, memberships
right).

**Pourquoi / Why :** Sur les terminaux Sunmi (V2s portrait, D3 mini paysage),
quand il y avait beaucoup d'informations (plusieurs monnaies, adhésions), le
contenu débordait de l'écran et le bouton RETOUR — indispensable — devenait
inaccessible, obligeant à redémarrer l'application.
/ On Sunmi terminals (V2s portrait, D3 mini landscape), when there was a lot of
information (several currencies, memberships), the content overflowed the screen
and the essential RETURN button became unreachable, forcing an app restart.

**Détails / Details :**
- Affichage du nom porteur `---` (cartes anonymes) masqué.
- Filet de sécurité paysage : une colonne trop chargée défile en interne sans
  jamais pousser les boutons hors de l'écran.
  / Anonymous-card holder name `---` is now hidden. Landscape safety net: an
  overloaded column scrolls internally without pushing the buttons off-screen.

### Fichiers modifiés / Modified files
| Fichier / File | Changement / Change |
|---|---|
| `webview/static/webview/css/modele00.css` | Styles `.popup-wallet*` (carte dense), layout `.popup-retour` (corps / colonnes / actions ancrées), media query paysage 2 colonnes, montants héros `nowrap` |
| `webview/static/webview/js/RetourPosts.js` | `messageRetourAssets()` génère la carte dense ; assemblage du retour (succès + erreur) en corps/colonnes/actions ; nom porteur `---`/vide masqué |
| `webview/templates/popup_check_carte.html` | Même structure (colonnes + carte dense + zone d'actions) ; fallback Fedow conservé à l'identique |

### Migration
- **Migration nécessaire / Migration required :** Non / No (CSS, JS et template uniquement)

### Compatibilité / Compatibility
- Toutes les classes `test-*` (vente + lecture de carte) sont préservées : aucun
  test E2E ni Django impacté. Aucun nouveau texte traduisible (pas de
  `makemessages`).
  / All `test-*` classes (sale + card check) preserved: no E2E or Django test
  impacted. No new translatable string (no `makemessages`).
