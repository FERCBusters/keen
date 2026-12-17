// Keen's navigation menus and the other names the search dialog finds their
// pages by. The navbar's Risks and ISMS menus are drawn from these lists, and
// the search dialog reads its pages from the drawn navbar, so a page is found
// exactly where the navigation offers it.

export const RISK_MENU = [
  {
    label: 'Risks dashboard',
    href: '/risks.html',
    words: 'register assessment heat map treatment',
  },
  { label: 'Add a risk', href: '/risk-wizard.html', words: 'new create wizard' },
  {
    label: 'PESTLE(E) method',
    href: '/risks.html?tab=pestle',
    words: 'pestlee political economic social technological legal environmental ethical context',
  },
  {
    label: 'Keen Mitigator',
    href: '/mitigator.html',
    icon: '/keen-mitigator-64.png',
    words: 'mitigation library treatments suggestions',
  },
];

export const ISMS_MENU = [
  { label: 'ISMS overview', href: '/isms.html', words: 'information security management system' },
  { label: 'Objectives', href: '/isms.html?tab=objectives', words: 'goals targets' },
  {
    label: 'SWOT analysis',
    href: '/swot.html',
    words: 'strengths weaknesses opportunities threats',
  },
  {
    label: 'Legal register',
    href: '/legal-register.html',
    words: 'laws legislation regulations regulatory contractual compliance requirements',
  },
  {
    label: 'Effectiveness measures',
    href: '/isms.html?tab=effectiveness',
    words: 'metrics kpis measurements',
  },
  { label: 'Quizzes', href: '/quizzes.html', words: 'quiz training awareness tests' },
  {
    label: 'Policies & processes',
    href: '/isms.html?tab=documents',
    words: 'documents policy procedures process',
  },
  {
    label: 'Organisation chart',
    href: '/isms.html?tab=org',
    words: 'organization org roles structure',
  },
  {
    label: 'Asset matrix',
    href: '/isms.html?tab=assets',
    words: 'assets inventory stock hardware equipment',
  },
  {
    label: 'Licences',
    href: '/isms.html?tab=licenses',
    words: 'licenses licence keys subscriptions renewals codes',
  },
  {
    label: 'People & vendors / 3rd parties',
    href: '/assurance.html',
    words: 'staff suppliers vendor third party assurance',
  },
  { label: 'Access control matrix', href: '/isms.html?tab=access', words: 'permissions rights' },
  {
    label: 'Minutes of meetings',
    href: '/isms.html?tab=meetings',
    words: 'meeting management review',
  },
  { divider: true },
  { label: 'Statement of Applicability', href: '/statement-of-applicability.html', words: 'soa' },
];

// Other names for the design system's links and Keen's own, by link key.
export const LINK_WORDS = {
  controls: 'catalogue framework requirements annex',
  clauses: 'framework requirements standard',
  events: 'evidence logs activity',
  sources: 'evidence connections collectors integrations ingest',
  stories: 'narratives timelines activity',
  incidents: 'breaches response activity',
  anomalies: 'spikes quiet alerts unusual activity',
  audits: 'audit assessment sampling review',
  map: 'graph relationships links',
  chat: 'assistant ask',
  admin: 'administration settings users accounts groups permissions configuration',
};

export const HELP_WORDS = 'documentation handbook guide manual';
export const SETTINGS_WORDS = 'account preferences profile password security theme';
