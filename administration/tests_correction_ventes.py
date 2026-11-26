"""
Tests de la correction des ventes : virement bancaire dans le ticket Z,
et commande `remplacer_articles_vendus`.
/ Tests for sales correction: bank transfer in ticket Z, and the
`remplacer_articles_vendus` command.

LOCALISATION : administration/tests_correction_ventes.py

Ces tests n'ont pas besoin de Fedow : ils creent seulement les objets utiles.
/ These tests do not need Fedow: they only create the objects they use.

Lancement / Run :
    docker exec laboutik_django poetry run python manage.py test administration.tests_correction_ventes
"""
from datetime import datetime, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch
from uuid import uuid4

import pytz
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from APIcashless.models import (
    ArticleVendu, Articles, Categorie, MoyenPaiement, PointDeVente, TauxTVA,
)
from administration.ticketZ import TicketZ


class CorrectionVentesTestCase(TestCase):
    """
    Prepare une soiree : un point de vente, une categorie a 10 % de TVA,
    des articles generiques et les moyens de paiement utiles.
    / Sets up an evening: one point of sale, a 10% VAT category, generic articles.
    """

    def setUp(self):
        # Le ticket Z lit ces moyens de paiement par leur categorie : ils doivent exister.
        # Certains sont deja crees par les migrations (ex : 0252 cree le virement),
        # d'ou le get_or_create sur la categorie.
        # / Ticket Z looks these payment methods up by category. Some already
        # exist from migrations (e.g. 0252 creates bank transfer).
        self.especes, _created = MoyenPaiement.objects.get_or_create(
            categorie=MoyenPaiement.CASH, defaults={"name": "Espèces"})
        self.virement, _created = MoyenPaiement.objects.get_or_create(
            categorie=MoyenPaiement.TRANSFER, defaults={"name": "Virement bancaire"})
        MoyenPaiement.objects.get_or_create(
            categorie=MoyenPaiement.LOCAL_EURO, defaults={"name": "TestCoin"})
        MoyenPaiement.objects.get_or_create(
            categorie=MoyenPaiement.LOCAL_GIFT, defaults={"name": "TestCoin Cadeau"})

        self.taux_tva_10 = TauxTVA.objects.create(name="Dix pour cent", taux=Decimal("10.00"))
        self.categorie_snack = Categorie.objects.create(name="Snack", tva=self.taux_tva_10)
        self.point_de_vente_bar = PointDeVente.objects.create(name="Bar")

        self.article_frites = Articles.objects.create(
            name="Frites", prix=Decimal("4.00"), categorie=self.categorie_snack,
            methode_choices=Articles.VENTE,
        )
        self.article_the = Articles.objects.create(
            name="Thé", prix=Decimal("2.00"), categorie=self.categorie_snack,
            methode_choices=Articles.VENTE,
        )

        self.debut_de_soiree = timezone.now() - timedelta(hours=4)
        self.fin_de_soiree = timezone.now() + timedelta(minutes=5)

    def creer_une_ligne_de_vente(self, article, prix, quantite, moyen_paiement, date_de_la_vente=None):
        """
        Cree une ligne de vente, datee par defaut dans la soiree.
        / Creates a sale line, dated within the evening by default.
        """
        if date_de_la_vente is None:
            date_de_la_vente = timezone.now() - timedelta(hours=1)
        return ArticleVendu.objects.create(
            article=article,
            prix=prix,
            qty=quantite,
            tva=Decimal("10.00"),
            moyen_paiement=moyen_paiement,
            pos=self.point_de_vente_bar,
            commande=uuid4(),
            date_time=date_de_la_vente,
        )


class VirementDansTicketZTest(CorrectionVentesTestCase):

    def test_ligne_negative_en_virement_baisse_le_ca_sans_toucher_aux_especes(self):
        # 30 EUR de frites en especes, puis -10 EUR reverses par virement
        # / 30 EUR of fries in cash, then -10 EUR handed over by bank transfer
        self.creer_une_ligne_de_vente(self.article_frites, Decimal("4.00"), Decimal("5"), self.especes)
        self.creer_une_ligne_de_vente(self.article_frites, Decimal("10.00"), Decimal("1"), self.especes)

        # La ligne negative est creee comme dans la procedure du CHANGELOG (entree 4) :
        # un article VENTE qui porte une categorie sans TVA. Le pre_save copie cette
        # categorie sur la ligne ; sans elle, la ligne sortirait du total TTC.
        # / The negative line is created as in the CHANGELOG procedure (entry 4).
        categorie_reversement = Categorie.objects.create(name="Reversement")
        article_reversement = Articles.objects.create(
            name="Reversement structure X", prix=0, categorie=categorie_reversement,
            methode_choices=Articles.VENTE,
        )
        ArticleVendu.objects.create(
            article=article_reversement, prix=Decimal("-10.00"), qty=1, tva=0,
            moyen_paiement=self.virement, pos=self.point_de_vente_bar, commande=uuid4(),
            date_time=timezone.now() - timedelta(minutes=30),
        )

        ticket_z = TicketZ(start_date=self.debut_de_soiree, end_date=self.fin_de_soiree)
        self.assertTrue(ticket_z.calcul_valeurs())

        self.assertEqual(ticket_z.total_TTC, Decimal("20.00"))
        self.assertEqual(ticket_z.dict_moyenPaiement_euros[self.especes.name], Decimal("30.00"))
        self.assertEqual(ticket_z.dict_moyenPaiement_euros[self.virement.name], Decimal("-10.00"))


class RemplacerArticlesVendusTest(CorrectionVentesTestCase):

    def lancer_la_commande(self, reponses_tapees, texte_debut=None, texte_fin=None):
        """
        Lance la commande en simulant les reponses tapees au clavier.
        Par defaut, le creneau est la soiree preparee dans setUp.
        / Runs the command, simulating keyboard answers.
        """
        if texte_debut is None:
            texte_debut = self.debut_de_soiree.isoformat()
        if texte_fin is None:
            texte_fin = self.fin_de_soiree.isoformat()
        sortie = StringIO()
        with patch("builtins.input", side_effect=reponses_tapees):
            call_command(
                "remplacer_articles_vendus",
                "--debut", texte_debut,
                "--fin", texte_fin,
                stdout=sortie,
            )
        return sortie.getvalue()

    def test_frites_et_the_deviennent_repas_cree_une_seule_fois(self):
        ligne_frites = self.creer_une_ligne_de_vente(self.article_frites, Decimal("4.00"), Decimal("2"), self.especes)
        ligne_the = self.creer_une_ligne_de_vente(self.article_the, Decimal("2.00"), Decimal("1"), self.especes)

        # Ordre d'affichage : Frites, puis Thé (tri par nom).
        # / Display order: Frites, then Thé (sorted by name).
        self.lancer_la_commande(["Repas", "o", "repas", "oui"])

        articles_repas = Articles.objects.filter(name__iexact="Repas")
        self.assertEqual(articles_repas.count(), 1)
        article_repas = articles_repas.first()

        ligne_frites.refresh_from_db()
        ligne_the.refresh_from_db()
        self.assertEqual(ligne_frites.article, article_repas)
        self.assertEqual(ligne_the.article, article_repas)

        # Montants, categorie et TVA ne bougent pas
        # / Amounts, category and VAT are unchanged
        self.assertEqual(ligne_frites.prix, Decimal("4.00"))
        self.assertEqual(ligne_frites.qty, Decimal("2"))
        self.assertEqual(ligne_frites.categorie, self.categorie_snack)
        self.assertEqual(ligne_frites.tva, Decimal("10.00"))
        self.assertEqual(ligne_the.categorie, self.categorie_snack)
        self.assertEqual(ligne_the.tva, Decimal("10.00"))

        # L'article cree prend la categorie de l'article d'origine. Sinon, un futur
        # enregistrement d'une ligne dans l'admin lui mettrait une categorie vide (pre_save).
        # / The created article takes the source article's category.
        self.assertEqual(article_repas.categorie, self.categorie_snack)

    def test_date_sans_fuseau_lue_dans_le_fuseau_du_lieu(self):
        # Le lieu est a Paris (valeur par defaut de Configuration.fuseau_horaire).
        # Vente a 18h30 heure de Paris, soit 17h30 UTC.
        # Si « 18:00 » etait lu en UTC, la vente serait hors du creneau.
        # / Venue in Paris. Sale at 18:30 Paris time (17:30 UTC).
        fuseau_de_paris = pytz.timezone("Europe/Paris")
        date_de_la_vente = fuseau_de_paris.localize(datetime(2026, 11, 22, 18, 30))
        ligne_frites = self.creer_une_ligne_de_vente(
            self.article_frites, Decimal("4.00"), Decimal("1"), self.especes,
            date_de_la_vente=date_de_la_vente,
        )

        self.lancer_la_commande(
            ["Repas", "o", "oui"],
            texte_debut="2026-11-22T18:00",
            texte_fin="2026-11-22T23:00",
        )

        ligne_frites.refresh_from_db()
        self.assertEqual(ligne_frites.article.name, "Repas")

    def test_sans_oui_rien_ne_change(self):
        ligne_frites = self.creer_une_ligne_de_vente(self.article_frites, Decimal("4.00"), Decimal("2"), self.especes)
        self.creer_une_ligne_de_vente(self.article_the, Decimal("2.00"), Decimal("1"), self.especes)

        self.lancer_la_commande(["Repas", "o", "", "non"])

        ligne_frites.refresh_from_db()
        self.assertEqual(ligne_frites.article, self.article_frites)
        self.assertFalse(Articles.objects.filter(name__iexact="Repas").exists())
