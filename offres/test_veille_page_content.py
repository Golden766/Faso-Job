"""Tests de la lecture des pages et de la normalisation des rubriques.

Aucun test ne sort sur le reseau : les pages des trois sites sont
reproduites sous forme de fixtures. Ce qui est verifie :

- les donnees structurees `JobPosting` sont lues en priorite ;
- le contenu principal est isole des menus, publicites et commentaires ;
- une page reservee aux abonnes ou construite en JavaScript est signalee ;
- les rubriques des sites sont ramenees aux champs Faso Job ;
- les documents ne restent pas melanges aux missions.
"""

from unittest import mock

from django.test import TestCase

from .veille import collectors, http, page_content
from .veille.sections import (
    apply_section_fallbacks,
    section_hint,
    split_sections,
)

PAGE_EMPLOISBURKINA_BF = """
<html>
<head>
  <title>Charge de suivi-evaluation - Emplois Burkina</title>
  <link rel="canonical" href="/offres/charge-suivi-evaluation">
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "JobPosting",
    "title": "Charge de suivi-evaluation",
    "description": "<p>L ONG recrute un charge de suivi-evaluation.</p>",
    "datePosted": "2026-11-20",
    "validThrough": "2026-12-15T17:00:00",
    "hiringOrganization": {"@type": "Organization", "name": "ONG Exemple"},
    "jobLocation": {
      "@type": "Place",
      "address": {
        "@type": "PostalAddress",
        "addressLocality": "Ouagadougou",
        "addressCountry": "BF"
      }
    },
    "employmentType": "CDD",
    "baseSalary": {
      "@type": "MonetaryAmount",
      "currency": "XOF",
      "value": {
        "@type": "QuantitativeValue",
        "minValue": 400000,
        "maxValue": 600000,
        "unitText": "par mois"
      }
    },
    "educationRequirements": "Bac+5",
    "experienceRequirements": "3 ans",
    "skills": ["Suivi-evaluation", "Collecte de donnees"]
  }
  </script>
</head>
<body>
  <header class="site-header">
    <nav>Accueil | Offres | Contact</nav>
  </header>
  <div class="ad">Publicite sans rapport</div>
  <main>
    <article class="job-detail">
      <h1>Charge de suivi-evaluation</h1>
      <h2>Missions principales</h2>
      <ul>
        <li>Concevoir les outils de suivi</li>
        <li>Analyser les donnees</li>
      </ul>
      <h2>Profil recherche</h2>
      <p>Bac+5 en statistiques</p>
      <h2>Documents a fournir</h2>
      <ul>
        <li>CV</li>
        <li>Lettre de motivation</li>
      </ul>
    </article>
  </main>
  <div class="comments">Commentaire sans rapport avec le recrutement</div>
  <div class="related">Une autre offre a decouvrir</div>
  <footer>Mentions legales</footer>
</body>
</html>
"""

PAGE_EMPLOISBURKINA_COM = """
<html>
<head><title>Assistant administratif</title></head>
<body>
  <main>
    <h1>Assistant administratif</h1>
    <h2>Attributions</h2>
    <p>Gerer les dossiers et le courrier.</p>
    <h2>Dossier de candidature</h2>
    <p>CV et diplome.</p>
    <p>Envoyer le dossier a recrutement@exemple.bf.</p>
  </main>
</body>
</html>
"""

PAGE_UMO_INTERIM = """
<html>
<head><title>Secretaire - UMO Interim</title></head>
<body>
  <div class="menu">Nos agences | Nos offres</div>
  <div class="job-offer">
    <h1>Secretaire</h1>
    <h2>Profil recherche</h2>
    <p>Bac+2 en secretariat, 2 ans d experience.</p>
    <h2>Comment postuler</h2>
    <p>Par e-mail a recrutement@umo.test ou par telephone au 70 00 00 00.</p>
    <h2>Horaires</h2>
    <p>Lundi au vendredi, 8h-17h.</p>
  </div>
  <div class="share">Partager sur Facebook</div>
</body>
</html>
"""

PAGE_ABONNES = """
<html><head><title>Offre exclusive</title></head><body>
<main>
  <h1>Directeur financier</h1>
  <p>Contenu reserve aux abonnes. Abonnez-vous pour lire la suite.</p>
</main>
</body></html>
"""

PAGE_JAVASCRIPT = """
<html><head><title>Offre</title>
<script src="/app.js"></script><script src="/vendor.js"></script>
<script src="/runtime.js"></script></head>
<body><div id="root"></div></body></html>
"""


class JobPostingTestCase(TestCase):
    """Les donnees structurees Schema.org."""

    def test_a_job_posting_is_read_before_the_visible_text(self):
        content = page_content.extract_page_content(
            PAGE_EMPLOISBURKINA_BF,
            url='https://emploisburkina.bf/offres/charge-suivi-evaluation',
        )

        self.assertEqual(content.structured['title'], 'Charge de suivi-evaluation')
        self.assertEqual(content.structured['company_name'], 'ONG Exemple')
        self.assertEqual(content.structured['location'], 'Ouagadougou')
        self.assertEqual(content.structured['employment_country'], 'BF')
        self.assertEqual(content.structured['employment_type'], 'CDD')
        self.assertEqual(content.structured['published_at'], '2026-11-20')
        self.assertEqual(content.structured['deadline'], '2026-12-15')
        self.assertEqual(content.structured['deadline_time'], '17:00')
        self.assertEqual(content.structured['salary_min'], '400000')
        self.assertEqual(content.structured['salary_max'], '600000')
        self.assertEqual(content.structured['salary_currency'], 'XOF')
        self.assertEqual(content.structured['salary_note'], 'par mois')
        self.assertEqual(content.structured['required_education'], 'Bac+5')
        self.assertEqual(content.structured['experience_required'], '3 ans')
        self.assertIn('Suivi-evaluation', content.structured['required_skills'])

    def test_the_main_content_excludes_menus_ads_and_comments(self):
        content = page_content.extract_page_content(
            PAGE_EMPLOISBURKINA_BF,
            url='https://emploisburkina.bf/offres/charge-suivi-evaluation',
        )

        self.assertIn('Concevoir les outils de suivi', content.text)
        self.assertIn('Lettre de motivation', content.text)
        for parasite in (
            'Accueil',
            'Publicite sans rapport',
            'Commentaire sans rapport',
            'Une autre offre',
            'Mentions legales',
        ):
            self.assertNotIn(parasite, content.text)

    def test_the_canonical_address_is_absolute(self):
        content = page_content.extract_page_content(
            PAGE_EMPLOISBURKINA_BF,
            url='https://emploisburkina.bf/offres/charge-suivi-evaluation',
        )

        self.assertEqual(
            content.canonical_url,
            'https://emploisburkina.bf/offres/charge-suivi-evaluation',
        )

    def test_a_paywalled_page_is_signaled_without_bypass(self):
        content = page_content.extract_page_content(PAGE_ABONNES)

        self.assertTrue(content.paywalled)
        self.assertTrue(content.limitations)
        self.assertIn('abonnes', ' '.join(content.limitations).lower())

    def test_a_javascript_page_is_signaled(self):
        content = page_content.extract_page_content(PAGE_JAVASCRIPT)

        self.assertTrue(content.js_required)
        self.assertTrue(content.limitations)

    def test_a_page_without_structured_data_still_gives_its_main_text(self):
        content = page_content.extract_page_content(
            PAGE_UMO_INTERIM,
            url='https://umo-interim.com/jobs/secretaire',
        )

        self.assertEqual(content.structured, {})
        self.assertIn('Bac+2 en secretariat', content.text)
        self.assertNotIn('Nos agences', content.text)
        self.assertNotIn('Partager sur Facebook', content.text)


class SectionsTestCase(TestCase):
    """La reconnaissance des rubriques des sites."""

    def test_emploisburkina_sections_are_split(self):
        text = page_content.extract_page_content(PAGE_EMPLOISBURKINA_BF).text
        sections = split_sections(text)

        self.assertIn('Concevoir les outils de suivi', sections['missions'])
        self.assertIn('Bac+5 en statistiques', sections['required_profile'])
        self.assertIn('CV', sections['required_documents'])
        self.assertIn('Lettre de motivation', sections['required_documents'])

    def test_umo_sections_are_split(self):
        text = page_content.extract_page_content(PAGE_UMO_INTERIM).text
        sections = split_sections(text)

        self.assertIn('Bac+2 en secretariat', sections['required_profile'])
        self.assertIn('recrutement@umo.test', sections['application'])

    def test_a_text_without_headings_has_no_sections(self):
        text = (
            'Nous recrutons un assistant comptable a Ouagadougou. '
            'Envoyer un CV a recrutement@exemple.bf.'
        )

        self.assertEqual(split_sections(text), {})
        self.assertEqual(section_hint(text), '')

    def test_the_documents_block_is_removed_from_missions(self):
        text = """
        Missions
        Gerer les dossiers.
        Documents a fournir
        CV
        Lettre de motivation
        """
        extracted = {
            'title': 'Assistant administratif',
            'missions': 'Gerer les dossiers.\nCV\nLettre de motivation',
            'required_documents': '',
        }

        result = apply_section_fallbacks(extracted, text)

        self.assertEqual(result['required_documents'], 'CV\nLettre de motivation')
        self.assertEqual(result['missions'], 'Gerer les dossiers.')

    def test_a_field_is_not_invented_when_no_heading_exists(self):
        text = 'Nous recrutons un assistant comptable a Ouagadougou.'
        extracted = {'title': 'Assistant comptable', 'missions': ''}

        result = apply_section_fallbacks(extracted, text)

        self.assertEqual(result.get('missions'), '')
        self.assertEqual(result.get('required_documents', ''), '')

    def test_a_documents_heading_is_not_taken_for_application_instructions(self):
        text = """
        Dossier de candidature
        CV
        Diplome
        Comment postuler
        Envoyer le dossier a recrutement@exemple.bf
        """
        sections = split_sections(text)

        self.assertEqual(sections['required_documents'], 'CV\nDiplome')
        self.assertIn('recrutement@exemple.bf', sections['application'])


class CollectUrlPageContentTestCase(TestCase):
    """La collecte d'un lien conserve l'adresse exacte et les donnees utiles."""

    def setUp(self):
        self.fetch = mock.patch.object(
            http,
            'fetch',
            return_value=http.FetchResult(
                url='https://emploisburkina.bf/offres/charge-suivi-evaluation?utm=1',
                status_code=200,
                text=PAGE_EMPLOISBURKINA_BF,
            ),
        )
        self.fetch_mock = self.fetch.start()
        self.addCleanup(self.fetch.stop)

    def test_the_requested_url_and_the_final_url_are_kept_apart(self):
        requested = 'https://emploisburkina.bf/offres/charge-suivi-evaluation'
        result = collectors.collect_url(requested)

        self.assertEqual(result.count, 1)
        item = result.items[0]
        self.assertEqual(item.url, requested)
        self.assertEqual(
            item.final_url,
            'https://emploisburkina.bf/offres/charge-suivi-evaluation?utm=1',
        )
        self.assertEqual(
            item.canonical_url,
            'https://emploisburkina.bf/offres/charge-suivi-evaluation',
        )
        self.assertEqual(item.structured_data['company_name'], 'ONG Exemple')

    def test_a_short_paywalled_page_is_refused(self):
        self.fetch_mock.return_value = http.FetchResult(
            url='https://emploisburkina.bf/offres/exclusif',
            status_code=200,
            text=PAGE_ABONNES,
        )

        result = collectors.collect_url(
            'https://emploisburkina.bf/offres/exclusif'
        )

        self.assertEqual(result.count, 0)
        self.assertTrue(result.errors)
        self.assertIn('abonnes', result.errors[0].lower())
