"""
Remplace des articles dans l'historique des ventes, sur un creneau donne.
/ Replaces articles in the sales history, over a given time window.

LOCALISATION : administration/management/commands/remplacer_articles_vendus.py

A QUOI CA SERT :
Des benevoles ont parfois utilise des articles generiques pour composer un prix.
Par exemple : 2 « Frites » a 4 € et 1 « The » a 2 € pour vendre un repas a 10 €.
Cette commande permet de dire « Frites -> Repas » et de corriger l'historique.
Ensuite, on relance les clotures de caisse pour refaire les rapports.

CE QUI CHANGE : seulement le champ `article` des lignes ArticleVendu.

CE QUI NE CHANGE JAMAIS :
- `prix` et `qty` : le total de chaque ligne reste le meme. Les totaux par moyen
  de paiement restent donc justes, et LaBoutik reste d'accord avec Fedow.
- `tva` et `categorie` : le ticket Z calcule la TVA a partir de la categorie de
  la ligne. Garder la categorie, c'est garder la TVA.
- `prix_achat`, `moyen_paiement`, `carte`, `pos`, `responsable`, `date_time`.

LIMITES A CONNAITRE :
- Le remplacement vaut pour TOUTES les lignes d'un article dans le creneau.
  Si de vraies frites ont aussi ete vendues, elles deviennent aussi « Repas ».
  Seule l'option --pos permet de filtrer.
- Les prix ne sont pas regroupes : « 2 Frites a 4 € + 1 The a 2 € » devient
  « 2 Repas a 4 € + 1 Repas a 2 € », et non « 1 Repas a 10 € ».
  Le rapport affiche donc une ligne « Repas » par prix.

INDISPENSABLE : on modifie avec `queryset.update()`, jamais avec `.save()`.
Le post_save d'ArticleVendu (APIcashless/signals.py) se relance a chaque save :
il relancerait la fidelite, le cashback et l'impression directe.
Le pre_save, lui, ecraserait la categorie avec celle du nouvel article.

ATTENTION AU PRE_SAVE APRES COUP : si quelqu'un enregistre plus tard une ligne
corrigee dans l'admin, le pre_save lui donne la categorie de son article.
C'est pourquoi un article cree ici recoit la categorie de l'article d'origine,
et le recapitulatif previent quand les categories different.

FLUX :
1. Liste les articles vendus (methode VENTE) dans le creneau, avec le detail par prix.
2. Pour chaque article, demande par quoi le remplacer (Entree = garder).
3. Si l'article cible n'existe pas, propose de le creer.
4. Affiche le recapitulatif et demande de taper « oui ».
5. Applique tout dans une transaction. Verifie que chaque remplacement a
   modifie exactement les lignes prevues. Sinon, tout est annule.
6. Liste les clotures a recharger (bouton « -> Reload » de l'admin).

LES DATES sont lues dans le fuseau horaire du lieu (Configuration.fuseau_horaire),
pas dans settings.TIME_ZONE (souvent UTC).

EXEMPLE :
    python manage.py remplacer_articles_vendus --debut 2026-11-22T18:00 --fin 2026-11-23T04:00
"""
import dateutil.parser
import pytz
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Count, F, Sum
from django.utils import timezone

from APIcashless.models import ArticleVendu, Articles, ClotureCaisse, Configuration, PointDeVente


def lire_une_date(texte_de_la_date, fuseau_horaire_du_lieu):
    """
    Transforme un texte ISO en datetime avec fuseau horaire.
    Sans fuseau dans le texte, on prend celui du lieu, comme le ticket Z
    (voir start_end_event_4h_am dans administration/ticketZ.py).
    / Parses an ISO string into an aware datetime, in the venue's timezone if none given.
    """
    date_lue = dateutil.parser.parse(texte_de_la_date)
    if timezone.is_naive(date_lue):
        date_lue = fuseau_horaire_du_lieu.localize(date_lue, is_dst=None)
    return date_lue


class Command(BaseCommand):
    help = "Remplace des articles dans l'historique des ventes (sans toucher a la TVA ni aux montants)."

    def add_arguments(self, parser):
        parser.add_argument('--debut', required=True,
                            help="Debut du creneau, format ISO, heure du lieu. Ex : 2026-11-22T18:00")
        parser.add_argument('--fin', required=True,
                            help="Fin du creneau, format ISO, heure du lieu. Ex : 2026-11-23T04:00")
        parser.add_argument('--pos', required=False, default=None,
                            help="Nom du point de vente (optionnel). Sans ce nom : tous les points de vente.")

    def handle(self, *args, **options):
        fuseau_horaire_du_lieu = pytz.timezone(Configuration.get_solo().fuseau_horaire)
        debut_du_creneau = lire_une_date(options['debut'], fuseau_horaire_du_lieu)
        fin_du_creneau = lire_une_date(options['fin'], fuseau_horaire_du_lieu)
        if fin_du_creneau <= debut_du_creneau:
            raise CommandError("La fin doit etre apres le debut.")

        # Les lignes de vente du creneau. Seulement la methode VENTE :
        # les recharges, adhesions et retours consigne ne sont pas concernes.
        # / Sale lines of the window, VENTE method only.
        lignes_du_creneau = ArticleVendu.objects.filter(
            date_time__gte=debut_du_creneau,
            date_time__lte=fin_du_creneau,
            article__methode_choices=Articles.VENTE,
        )

        nom_du_point_de_vente = options['pos']
        if nom_du_point_de_vente:
            try:
                point_de_vente = PointDeVente.objects.get(name=nom_du_point_de_vente)
            except PointDeVente.DoesNotExist:
                raise CommandError(f"Point de vente introuvable : {nom_du_point_de_vente}")
            lignes_du_creneau = lignes_du_creneau.filter(pos=point_de_vente)

        # 1. Liste des articles vendus dans le creneau.
        # Le order_by() explicite est INDISPENSABLE sur chaque regroupement :
        # en Django 2.2, le Meta.ordering d'ArticleVendu (-date_time) entre sinon
        # dans le GROUP BY, et on obtient un groupe par horodatage.
        # / 1. Articles sold in the window. Explicit order_by() is required:
        # in Django 2.2, Meta.ordering otherwise leaks into GROUP BY.
        articles_vendus_dans_le_creneau = lignes_du_creneau.values(
            'article', 'article__name',
        ).annotate(
            nombre_de_lignes=Count('pk'),
            quantite_totale=Sum('qty'),
            total_vendu=Sum(F('qty') * F('prix')),
        ).order_by('article__name')

        if not articles_vendus_dans_le_creneau:
            self.stdout.write("Aucune vente dans ce creneau.")
            return

        # Detail par prix, pour voir ce que chaque article a servi a composer
        # / Breakdown by price, to see what each article was used for
        detail_par_article_et_prix = lignes_du_creneau.values(
            'article', 'prix',
        ).annotate(
            quantite_totale=Sum('qty'),
            total_vendu=Sum(F('qty') * F('prix')),
        ).order_by('article__name', 'prix')

        self.stdout.write(
            f"\nVentes du {timezone.localtime(debut_du_creneau, fuseau_horaire_du_lieu)} "
            f"au {timezone.localtime(fin_du_creneau, fuseau_horaire_du_lieu)} :\n"
        )
        for article_vendu in articles_vendus_dans_le_creneau:
            self.stdout.write(
                f"  - {article_vendu['article__name']} : "
                f"{article_vendu['nombre_de_lignes']} ligne(s), "
                f"quantite {article_vendu['quantite_totale']:.2f}, "
                f"total {article_vendu['total_vendu']:.2f} EUR"
            )
            for detail in detail_par_article_et_prix:
                if detail['article'] != article_vendu['article']:
                    continue
                self.stdout.write(
                    f"      a {detail['prix']:.2f} EUR : quantite {detail['quantite_totale']:.2f}, "
                    f"total {detail['total_vendu']:.2f} EUR"
                )

        # 2 et 3. Pour chaque article, on demande par quoi le remplacer.
        # Chaque remplacement est un dictionnaire :
        # {source, cible (Articles ou None si a creer), nom_cible, categorie_cible, pk_des_lignes}
        # Les pk des lignes sont lus MAINTENANT, avant toute modification.
        # Sinon une chaine « A -> B » puis « B -> C » deplacerait aussi les anciens A.
        # / For each article, ask for its replacement. Line pks are captured now,
        # before any update, so that chained replacements stay independent.
        self.stdout.write("\nPour chaque article, tapez le nom du nouvel article (Entree = garder).\n")
        liste_des_remplacements = []

        # Articles a creer, indexes par nom en minuscules :
        # {"repas": {"nom": "Repas", "categorie": <Categorie ou None>}}
        # / Articles to create, keyed by lowercase name.
        articles_a_creer = {}

        for article_vendu in articles_vendus_dans_le_creneau:
            article_source = Articles.objects.get(pk=article_vendu['article'])
            nom_tape = input(f"« {article_source.name} » -> ").strip()

            if not nom_tape:
                continue

            article_cible, nom_de_la_cible = self.trouver_ou_preparer_la_cible(
                nom_tape, article_source, articles_a_creer,
            )
            if nom_de_la_cible is None:
                self.stdout.write(f"  « {article_source.name} » est garde.")
                continue

            if article_cible is not None and article_cible.pk == article_source.pk:
                self.stdout.write("  Meme article, rien a changer.")
                continue

            if article_cible is not None:
                categorie_cible = article_cible.categorie
            else:
                categorie_cible = articles_a_creer[nom_de_la_cible.lower()]['categorie']

            pk_des_lignes_a_changer = list(
                lignes_du_creneau.filter(article=article_source).values_list('pk', flat=True)
            )
            liste_des_remplacements.append({
                'source': article_source,
                'cible': article_cible,
                'nom_cible': nom_de_la_cible,
                'categorie_cible': categorie_cible,
                'pk_des_lignes': pk_des_lignes_a_changer,
            })

        if not liste_des_remplacements:
            self.stdout.write("\nAucun remplacement demande. Rien n'a ete modifie.")
            return

        # 4. Recapitulatif et confirmation
        # / 4. Summary and confirmation
        self.stdout.write("\nRecapitulatif :")
        for remplacement in liste_des_remplacements:
            mention_creation = ""
            if remplacement['cible'] is None:
                mention_creation = f" (nouvel article, categorie {remplacement['categorie_cible']}, cree a la validation)"
            self.stdout.write(
                f"  - {remplacement['source'].name} -> {remplacement['nom_cible']}{mention_creation} : "
                f"{len(remplacement['pk_des_lignes'])} ligne(s)"
            )

            # Les lignes gardent leur categorie. Si celle de l'article cible est
            # differente, un futur enregistrement dans l'admin la changera (pre_save).
            # / Lines keep their category; warn if the target's category differs.
            pk_categorie_cible = None
            if remplacement['categorie_cible'] is not None:
                pk_categorie_cible = remplacement['categorie_cible'].pk
            nombre_de_lignes_avec_une_autre_categorie = ArticleVendu.objects.filter(
                pk__in=remplacement['pk_des_lignes'],
            ).exclude(categorie=pk_categorie_cible).count()
            if nombre_de_lignes_avec_une_autre_categorie:
                self.stdout.write(self.style.WARNING(
                    f"    ATTENTION : {nombre_de_lignes_avec_une_autre_categorie} ligne(s) n'ont pas la "
                    f"categorie de « {remplacement['nom_cible']} » ({remplacement['categorie_cible']}). "
                    f"Elles la gardent, mais si quelqu'un les enregistre dans l'admin, "
                    f"elles prendront celle de l'article (et son taux de TVA)."
                ))
        self.stdout.write("Les prix, quantites, categories et taux de TVA des lignes ne changent pas.")

        confirmation = input("\nTapez « oui » pour appliquer : ").strip().lower()
        if confirmation != "oui":
            self.stdout.write("Annule. Rien n'a ete modifie.")
            return

        # 5. Application dans une transaction
        # / 5. Apply inside a transaction
        with transaction.atomic():
            # Creation des nouveaux articles. Ils ne sont sur aucun point de vente :
            # ils n'apparaissent pas en caisse. Prix 0 : on le complete dans l'admin si besoin.
            # / New articles are on no point of sale, price 0.
            articles_crees = {}
            for nom_en_minuscules, article_a_creer in articles_a_creer.items():
                articles_crees[nom_en_minuscules] = Articles.objects.create(
                    name=article_a_creer['nom'],
                    prix=0,
                    categorie=article_a_creer['categorie'],
                    methode_choices=Articles.VENTE,
                )
                self.stdout.write(f"  Article cree : {article_a_creer['nom']}")

            for remplacement in liste_des_remplacements:
                article_cible = remplacement['cible']
                if article_cible is None:
                    article_cible = articles_crees[remplacement['nom_cible'].lower()]

                # Seul le champ article change. Voir l'en-tete : jamais de .save().
                # / Only the article field changes. Never .save(), see header.
                nombre_de_lignes_modifiees = ArticleVendu.objects.filter(
                    pk__in=remplacement['pk_des_lignes'],
                ).update(article=article_cible)

                # Chaque ligne prevue doit avoir ete modifiee. Sinon, une ligne a
                # disparu entre la lecture et l'ecriture : on annule tout,
                # y compris les articles crees.
                # / Every planned line must be updated, otherwise roll everything back.
                nombre_de_lignes_prevues = len(remplacement['pk_des_lignes'])
                if nombre_de_lignes_modifiees != nombre_de_lignes_prevues:
                    raise CommandError(
                        f"{remplacement['source'].name} : {nombre_de_lignes_modifiees} ligne(s) modifiee(s) "
                        f"au lieu de {nombre_de_lignes_prevues}. Tout est annule, rien n'a ete modifie."
                    )

                self.stdout.write(
                    f"  {remplacement['source'].name} -> {article_cible.name} : "
                    f"{nombre_de_lignes_modifiees} ligne(s) modifiee(s)"
                )

        self.stdout.write(self.style.SUCCESS("\nRemplacement termine."))

        # 6. Les clotures qui couvrent le creneau doivent etre recalculees
        # / 6. Closures covering the window must be recomputed
        clotures_a_recharger = ClotureCaisse.objects.filter(
            start__lte=fin_du_creneau,
            end__gte=debut_du_creneau,
        ).order_by('start')

        if clotures_a_recharger:
            self.stdout.write("\nClotures a recharger (bouton « -> Reload » dans l'admin) :")
            for cloture in clotures_a_recharger:
                self.stdout.write(
                    f"  - {cloture.get_categorie_display()} : "
                    f"du {timezone.localtime(cloture.start, fuseau_horaire_du_lieu)} "
                    f"au {timezone.localtime(cloture.end, fuseau_horaire_du_lieu)} (id {cloture.pk})"
                )
        else:
            self.stdout.write("\nAucune cloture ne couvre ce creneau pour l'instant.")

    def trouver_ou_preparer_la_cible(self, nom_tape, article_source, articles_a_creer):
        """
        Cherche l'article cible par son nom (sans tenir compte des majuscules).
        Renvoie (article, nom) si l'article existe.
        Renvoie (None, nom) si l'article sera cree a la validation.
        Renvoie (None, None) si la personne renonce.
        Un article a creer recoit la categorie de l'article source qui l'a demande
        en premier.
        / Finds the target article by name, or prepares its creation
        (with the category of the first source article that asked for it).
        """
        nom_en_minuscules = nom_tape.lower()

        # Deja prevu a la creation pour un autre article : on reutilise.
        # / Already planned for creation: reuse it.
        if nom_en_minuscules in articles_a_creer:
            return None, articles_a_creer[nom_en_minuscules]['nom']

        articles_existants = list(Articles.objects.filter(
            name__iexact=nom_tape,
            methode_choices=Articles.VENTE,
        ))

        if len(articles_existants) == 1:
            return articles_existants[0], articles_existants[0].name

        if len(articles_existants) > 1:
            # Le nom d'un article n'est pas unique : on fait choisir.
            # / Article names are not unique: let the user pick.
            self.stdout.write(f"  Plusieurs articles s'appellent « {nom_tape} » :")
            numero = 1
            for article_existant in articles_existants:
                self.stdout.write(
                    f"    {numero}. {article_existant.name} "
                    f"(prix {article_existant.prix} EUR, categorie {article_existant.categorie})"
                )
                numero += 1
            numero_tape = input("  Numero (Entree = garder l'article d'origine) : ").strip()
            if not numero_tape.isdigit():
                return None, None
            index_choisi = int(numero_tape) - 1
            if index_choisi < 0 or index_choisi >= len(articles_existants):
                return None, None
            return articles_existants[index_choisi], articles_existants[index_choisi].name

        reponse = input(
            f"  « {nom_tape} » n'existe pas. Le creer dans la categorie {article_source.categorie} ? (o/n) : "
        ).strip().lower()
        if reponse != "o":
            return None, None

        articles_a_creer[nom_en_minuscules] = {
            'nom': nom_tape,
            'categorie': article_source.categorie,
        }
        return None, nom_tape
