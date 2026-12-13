// Explicit guide associations. Text and URLs are authored here, never taken from form data.
const topics = {
  start: [
    'Getting started',
    'using-start.html',
    'Collect evidence, map it to framework controls, and review what it supports. Framework scope determines which controls you work with.',
    'Choose a framework, then explore its evidence and coverage.',
  ],
  sources: [
    'Sources and inputs',
    'administrator-sources.html',
    'A source identifies an endpoint or account and its credentials. Inputs select the remote activity to collect. Mapping rules associate collected events with controls.',
    'Save a source, add its inputs, then collect evidence and inspect an event before creating a mapping rule.',
  ],
  connection: [
    'Define or edit a source',
    'administrator-define-source.html#define-a-source-connection',
    'The source name identifies where evidence came from. Endpoint and credentials belong to this connection. Saved credentials are encrypted on the server.',
    'Save stores these settings. Add inputs to choose what to collect; enabled sources with inputs can be collected on their schedule. RSS setup includes its feed input.',
  ],
  inputs: [
    'Choose what to collect',
    'administrator-connect-source.html',
    'An input selects a feed, account, repository, query or other remote collection within this source.',
    'Save makes the input available to scheduled and manual collection. Use Collect now to fetch evidence, then add a mapping rule to relate it to controls.',
  ],
  mapping: [
    'Map evidence to controls',
    'using-mapping.html',
    'A mapping rule selects events and associates them with the controls you choose. Preview the matches and confirm the source, input and framework.',
    "Save applies the rule to future matching evidence. Apply saved rule to past evidence also reconciles the rule's earlier mappings, removing associations it no longer supports.",
  ],
  events: [
    'Review evidence',
    'using-events.html',
    "Check the event's source connection, timestamp, structured fields and artifacts. Control mappings show where the event contributes evidence. Suggested controls match the event's wording against the catalogue; they are proposals for review, nothing is mapped until a rule is saved.",
    'Create a mapping rule from an event, or tick suggested controls and propose a rule with them. Sample the event into an audit, download a PDF or artifact ZIP, or comment on it. The guide explains each action.',
  ],
  sourceInsights: [
    'Source activity insights',
    'using-events-sources.html#source-insights',
    "Insights compare recent activity with this source's own history: how often it usually sends events, whether it has gone quiet, which days spiked and which summaries keep repeating.",
    'A quiet source can mean a stalled collector, expired credentials or a genuinely idle system; check collection before drawing a control conclusion. Open a repeated unmapped summary to see suggested controls for a rule.',
  ],
  controlRequirements: [
    'Control requirements',
    'using-frameworks-requirements.html#control-requirements',
    'Requirements brings together the policies and processes linked to a control, the evidence its mapping rules and the Diary supply, and its effectiveness measures with their latest results.',
    'Start with any part marked as needing attention: link a policy, add a mapping rule or Diary entry, or record a measure result. The guide explains each part.',
  ],
  frameworks: [
    'Frameworks and scope',
    'using-frameworks.html',
    'Frameworks organise controls and clauses. Scope determines which requirements your organisation includes. Cross-references can share evidence across frameworks.',
    'Review scope and inherited mappings deliberately when assessing coverage.',
  ],
  audits: [
    'Audits and sampling',
    'using-audits.html',
    'An audit groups a review, its scope, evidence samples and findings. Sampling records the evidence selected for that review.',
    'Check the audit scope and selected evidence before saving your sample or recording a finding.',
  ],
  auditTrail: [
    'Audit trail and change history',
    'administrator-audit-trail.html',
    'Entity changelog explains changes to controls, clauses and risks. Request audit trail shows recorded API activity, response status, timing and client metadata.',
    'Filter by user and the relevant entity or request path, then compare timestamps and field differences when investigating a change.',
  ],
  mitigator: [
    'Keen Mitigator',
    'using-risks-mitigator.html#mitigator',
    'Describe a concern in natural language. Local language matching suggests controls, similar existing risks, related assessment signals and reusable library scenarios in any framework.',
    'Analyse scenario produces suggestions; the mascot turns while it runs. Review matching terms, existing risks, control scope and ratings, then Create risk register entry saves the draft as a risk.',
  ],
  risks: [
    'Risks and treatments',
    'using-risks.html',
    'Record the risk, its owner, assessment and treatment. The Reusable Risk Library tab offers scenarios to adapt into your register. Associated controls connect treatments to evidence.',
    'Saving records your assessment. Review the selected controls and ownership as part of the treatment decision.',
  ],
  swot: [
    'SWOT analysis and objective planning',
    'using-swot.html',
    'Record context, significance and responses, then link framework controls, clauses and related records.',
    'Use quadrants, status boards and timelines to review the work. The guide explains hierarchy, comments and audit sampling.',
  ],
  legalRegister: [
    'Legal register',
    'using-isms-legal.html#legal-register',
    'List the laws, regulations and contractual requirements that apply, with their scope, owner, controls and related records.',
    'Add an assessment with its outcome and the next assessment date; the owner is reminded as that date falls due.',
  ],
  isms: [
    'ISMS records',
    'using-isms.html',
    'Maintain organisational records such as assets, documents, objectives, meetings and effectiveness measures alongside your evidence.',
    "Check owners, related records and scope before saving. Use the record's history where available to review changes.",
  ],
  account: [
    'Your account',
    'using-account.html',
    'Manage account preferences and the account settings available for your authentication method.',
    'Keep recovery information securely when setting up multi-factor authentication.',
  ],
  agents: [
    'Keen Agents',
    'administrator-agents.html',
    'Register an individual collector or create an enrollment profile for a fleet. Each agent receives its own evidence-submission credential.',
    'Save one-time credentials securely. Revoking a profile also revokes credentials issued through that profile.',
  ],
  retention: [
    'Evidence retention',
    'administrator-retention.html',
    'Retention controls how much evidence Keen keeps. Audit protection and stored-file cleanup are part of the retention workflow.',
    'Preview the affected records before saving a policy or confirming a purge. Read the retention guide before deleting evidence.',
  ],
  integrations: [
    'Custom API ingesters',
    'administrator-api-ingesters.html',
    'A connection supplies endpoint and authentication settings. The ingester defines requests, pagination and how response fields become evidence.',
    'Preview the response and field mappings before enabling scheduled collection.',
  ],
  identity: [
    'Accounts and access',
    'administrator-identity.html',
    'Accounts, groups and permissions control access to Keen. Administrators manage local account security and authentication settings.',
    'Check the effective permissions before saving. Deactivating an account invalidates its existing sessions.',
  ],
  scheduling: [
    'Run and schedule collection',
    'administrator-scheduling.html',
    'Collection fetches evidence from configured, enabled sources and inputs. A run reports its progress and any skipped inputs.',
    'Running an ingester collects evidence. Use historical mapping to apply a saved mapping rule to evidence already stored.',
  ],
  diary: [
    'Diary evidence',
    'administrator-diary.html',
    'Record a human observation as evidence, with enough context for a reviewer to understand its source and relevance.',
    'Saving creates an evidence record. Check its timestamp and content before submitting.',
  ],
  stories: [
    'Stories',
    'using-stories.html#stories',
    'A story collects the events that tell one account of what happened, in the order you choose, with a note on each step. Stories can be shared, commented on and sampled into audits.',
    'Add events from the Events list or a visualisation window, then arrange them on the timeline. The guide walks through starting, building and using a story.',
  ],
  incidents: [
    'Incidents',
    'using-incidents.html#incidents-workflow',
    'An incident is the working record of something that went wrong: its coordinator and experts, notes kept as it unfolds, its status, and the events, stories, records, controls and outside pages it concerns.',
    'Start an incident here or from the record that raised it, name its people, then gather events from their own Incidents tab and other records from Linked records. The guide covers who can see what.',
  ],
  anomalies: [
    'Anomalies',
    'using-events-anomalies.html#anomalies',
    "An anomaly is a change in a source's rhythm: a spike, a source gone quiet, or collection that keeps failing, judged against the source's own history. Sources that change together share one.",
    'Dismiss an anomaly, or make a story or an incident from it; nothing is created until you choose. An anomaly stays open when its change ends, and the ended ones listed can be dismissed together. Watched sources set how readily each source is reported.',
  ],
  map: [
    'Map',
    'using-operations-map.html#map',
    'The Map draws the records you can open and the links between them, so you can see what a control, risk or document is connected to and follow a thread from one record to the next.',
    'Choose a record to list what it is linked to, then show its related records to bring in its clauses, records and evidence sources. The legend hides or shows each kind of record.',
  ],
  storyFlow: [
    'Story flow chart',
    'using-stories-build.html#build-the-story',
    "The flow chart shows the story's items as boxes you drag into place and join with labelled arrows, for example from the sign-in to the export it led to.",
    'If you can edit the story, drag boxes, choose Link items to draw an arrow, then Save layout. Arrange by time resets the positions; the Timeline order is unchanged.',
  ],
  storyFramework: [
    'Story controls and clauses',
    'using-stories-build.html#story-controls-and-clauses',
    "A story's author assigns it the controls and clauses it is about, in the framework selected in the navigation bar. They sit beside the controls the story's events map to.",
    'If you can edit the story, type a control number or part of a title to search and add, or tick what applies in the list, then Save controls and clauses. Each control and clause lists the story back on its own page.',
  ],
  visualisations: [
    'Visualisations',
    'using-operations.html#visualisation-tabs',
    'The Visualisations tab charts the records you have filtered on this page. Histogram windows can open the matching events or start a story from them.',
    'Set your filters first; the charts follow them. The guide explains each chart and how to read the counts.',
  ],
  comments: [
    'Comments and incidents',
    'using-comments.html#comments-and-incidents',
    'A comment starts a discussion about a record and keeps it with the record. An incident gathers the events and records of something that went wrong, with its people and notes, and is tracked to resolution.',
    'Comment from the record itself so the thread stays attached. The guide covers who is notified, who can reply and who can see each thread.',
  ],
  changelog: [
    'Changelog',
    'administrator-audit-trail.html#audit-trail-entity-changes',
    'The Changelog tab lists recorded changes to this record: who changed which fields, and when, with the earlier and later values.',
    'Use it to understand an unexpected edit before changing anything else. The administrative Audit trail shows the surrounding requests.',
  ],
  context: [
    'Organisational context',
    'using-isms-context.html#context',
    'PESTLE(E) items record the external and internal factors your management system responds to, and the people, vendors / 3rd parties and assets each affects.',
    'Link each item to the controls or clauses it influences. The guide explains how context feeds objectives and risk assessment.',
  ],
  objectives: [
    'Objectives',
    'using-isms-objectives.html#objectives',
    'An objective states a measurable outcome, its owner and its due date, linked to the measures that show progress.',
    'Choose wording you can evaluate. The guide explains how SWOT responses and measures connect to objectives.',
  ],
  documents: [
    'Policies, processes and documents',
    'using-documents.html',
    'Write a policy in Keen, upload a document, or link one maintained elsewhere, and file it in the folder tree. Each saved revision of text written in Keen is kept, and every document can be linked to controls.',
    'Pick the workflow that matches where the document lives. The guide covers folders, revisions, comments and framework links.',
  ],
  peopleAssets: [
    'People, suppliers and assets',
    'using-people-assets.html',
    'The organisation chart, People directory, vendors / 3rd parties, asset matrix and access matrix describe who and what your controls protect.',
    'Keep owners current; assets, risks and access records reference them. The guide explains each matrix.',
  ],
  quizzes: [
    'Quizzes',
    'using-quizzes.html',
    "A quiz checks that people know your policies with multiple-choice and written questions. Each round's average is recorded on an effectiveness measure, so the controls it tests show the result.",
    'Write the questions and assign people or roles, then activate the quiz: a one-off quiz opens straight away, a scheduled one on its first round date. The guide covers privacy, grading and how scores win trophies.',
  ],
  quizResults: [
    'Quiz results and insights',
    'using-quizzes-results.html#read-the-results',
    "Results show each round: completion, the average score, the hardest and best-known questions and, for quiz managers, the wrong answers people choose most and each person's attempt.",
    'quiz.read sees a round once it has closed with every response graded and at least three people finished. The guide explains why.',
  ],
  quizGrading: [
    'Grading written answers',
    'using-quizzes-results.html#grade-written-answers',
    'Written answers are graded from 1 to 5 in half points, without names. An attempt completes with its score once its last written answer is graded.',
    'Read the guidance with each question, then choose a grade and add feedback. Your own answers wait for another quiz manager.',
  ],
  myQuizzes: [
    'Your quizzes',
    'using-quizzes-sit.html#sit-a-quiz',
    'The quizzes assigned to you, what to do next, and your level, streak and badges. Your answers are saved each time you move to the next page.',
    'Start or carry on a quiz before its due date. Your score shows when the quiz allows, and you can review your answers until its next round opens.',
  ],
  measures: [
    'Effectiveness measures',
    'using-measures.html',
    'A measure defines what you observe, its unit and target. Observations arrive by hand, from sources or through the measurement webhook.',
    'Check the unit and target before recording values. The guide explains automatic zeros and how to send measurements.',
  ],
  meetings: [
    'Meetings and decisions',
    'using-isms-meetings.html#meetings',
    'Meeting minutes record attendees, decisions and actions, and can be linked to the controls and records they concern.',
    'Record the decision and its owner, then link the records it affects. The guide covers follow-up and audit use.',
  ],
  soa: [
    'Statement of Applicability',
    'using-frameworks-controls.html#4-controls-clauses-and-applicability',
    'The Statement of Applicability records which controls are in scope, why, and what supports each decision.',
    'Review scope decisions deliberately; excluded controls need a reason. The guide explains applicability and inherited evidence.',
  ],
  adminOverview: [
    'Administration',
    'administrator.html',
    'Administration is where Keen is connected and shaped: the Workspace panes bring evidence in (agents, API ingesters, sources and mapping, frameworks, runners, diary, retention), Access manages users and groups, and System holds feature switches and the audit trail.',
    'Most installations start with Frameworks, then Sources & evidence mapping. The administrator handbook has one chapter per pane.',
  ],
  features: [
    'Features',
    'administrator-features.html#installation-features',
    'Feature switches hide whole workspaces or subsections for every user of this installation. Records, evidence and audit history are kept while a feature is off.',
    'Changes save immediately and apply to everyone, including administrators. Parent switches control their subsections; user permissions still apply on top.',
  ],
  accountSecurity: [
    'Account security',
    'using-account.html#local-account-security',
    'Manage your password, authenticator apps, security keys and recovery codes, and the e-mail addresses that may link an SSO identity.',
    'Store recovery codes somewhere safe before you need them. The guide explains what sign-in looks like afterwards.',
  ],
  notifications: [
    'Notifications',
    'using-account-notifications.html#notifications',
    'Your inbox lists the audits, quizzes, meeting minutes and measures that concern you, when someone else started or recorded them. Opening one marks it as read.',
    'Mark all as read clears the list without opening each record. The guide explains when a notification leaves the inbox.',
  ],
  chat: [
    'Keen chat',
    'using-account-chat.html#keen-chat',
    'Ask the language model your administrator chose about the records you can open. It reads Keen as you, and each change it proposes waits for your approval.',
    'Review files and records before you hand them to the assistant, and read every proposed change before you approve it.',
  ],
};
const sourceGuides = {
  elasticsearch: ['Elasticsearch', 'elasticsearch'],
  loki: ['Loki', 'loki'],
  github: ['GitHub', 'github'],
  forgejo: ['Forgejo', 'forgejo'],
  gitea: ['Gitea', 'gitea'],
  gitlab: ['GitLab', 'gitlab'],
  rss: ['RSS / Atom', 'rss'],
  jenkins: ['Jenkins', 'jenkins'],
  taiga: ['Taiga', 'taiga'],
  redmine: ['Redmine', 'redmine'],
  bookstack: ['BookStack', 'bookstack'],
  riskledger: ['Risk Ledger', 'riskledger'],
  op_events: ['1Password', '1password'],
  bitwarden: ['Bitwarden', 'bitwarden'],
  mosyle: ['Mosyle', 'mosyle'],
  cloudflare: ['Cloudflare', 'cloudflare'],
  google_workspace: ['Google Workspace', 'google-workspace'],
  cloudwatch_logs: ['Amazon CloudWatch Logs', 'cloudwatch'],
  aws: ['AWS', 'aws'],
  azure: ['Microsoft Entra ID and Azure', 'azure'],
  google_cloud: ['Google Cloud', 'google-cloud'],
  linode: ['Akamai Cloud (Linode)', 'linode'],
  digitalocean: ['DigitalOcean', 'digitalocean'],
  scaleway: ['Scaleway', 'scaleway'],
  webhook: ['Incoming webhooks', 'webhooks'],
  'keen-agent': ['Keen Agent', 'agents'],
};
const pages = {
  home: 'start',
  events: 'events',
  comments: 'comments',
  stories: 'stories',
  incidents: 'incidents',
  anomalies: 'anomalies',
  map: 'map',
  sources: 'sources',
  source: 'sources',
  controls: 'frameworks',
  clauses: 'frameworks',
  soa: 'soa',
  audits: 'audits',
  risks: 'risks',
  'risk-wizard': 'risks',
  pestle: 'context',
  mitigator: 'mitigator',
  account: 'account',
  notifications: 'notifications',
  chat: 'chat',
  isms: 'isms',
  'isms-document': 'documents',
  'isms-asset': 'peopleAssets',
  'asset-wizard': 'peopleAssets',
  licenses: 'peopleAssets',
  license: 'peopleAssets',
  'isms-access': 'peopleAssets',
  'isms-effectiveness-measure': 'measures',
  'isms-effectiveness-metric': 'measures',
  'isms-objective': 'objectives',
  'isms-meeting': 'meetings',
  quizzes: 'quizzes',
  quiz: 'quizzes',
  'quiz-take': 'myQuizzes',
};
// Pages that share another page's name and have a guide of their own.
const paths = { '/swot.html': 'swot', '/legal-register.html': 'legalRegister' };
// Tabs that change the subject of a page. Keys are the tab buttons' ids.
const tabs = {
  flowTab: 'storyFlow',
  frameworkTab: 'storyFramework',
  visualisationTab: 'swot',
  swotTab: 'swot',
  objectivesTab: 'objectives',
  documentsTab: 'documents',
  orgTab: 'peopleAssets',
  assetsTab: 'peopleAssets',
  accessControlTab: 'peopleAssets',
  effectivenessTab: 'measures',
  meetingsTab: 'meetings',
  soaTab: 'soa',
  sourceEffectivenessTab: 'measures',
  'security-tab': 'accountSecurity',
  'my-comments-tab': 'comments',
  'tab-comments': 'comments',
  'my-audits-tab': 'audits',
  'my-risks-tab': 'risks',
  'my-isms-objectives-tab': 'objectives',
  'my-isms-role-tab': 'peopleAssets',
  'my-isms-assets-tab': 'peopleAssets',
  'my-legal-items-tab': 'legalRegister',
  soaLegalTab: 'legalRegister',
  'my-meetings-tab': 'meetings',
  libraryTab: 'risks',
  newRiskScenarioTab: 'risks',
  controlPestleTab: 'context',
  clausePestleTab: 'context',
  soaPestleTab: 'context',
  soaSwotTab: 'swot',
  soaIsmsObjectivesTab: 'objectives',
  soaIsmsDocumentsTab: 'documents',
  soaIsmsEffectivenessTab: 'measures',
  soaIsmsOrgAssetsTab: 'peopleAssets',
  controlRequirementsTab: 'controlRequirements',
  controlItemsTab: 'risks',
  soaRisksTab: 'risks',
  controlEvidenceTab: 'events',
  sourceEventsTab: 'events',
  sourceInsightsTab: 'sourceInsights',
  quizQuestionsTab: 'quizzes',
  quizResultsTab: 'quizResults',
  quizGradingTab: 'quizGrading',
  'my-quizzes-tab': 'myQuizzes',
};
// Tabs that recur across pages are recognised by their id's ending.
const tabEndings = [
  ['VisualisationsTab', 'visualisations'],
  ['ChangelogTab', 'changelog'],
  ['changelogTab', 'changelog'],
  ['CommentsTab', 'comments'],
  ['commentsTab', 'comments'],
];
function activeTabTopic() {
  const tab = document.querySelector(
    '.nav-tabs .nav-link.active[role="tab"], .nav-tabs [role="tab"][aria-selected="true"]',
  );
  const id = tab?.id || '';
  return own(tabs, id) || tabEndings.find(([ending]) => id.endsWith(ending))?.[1] || null;
}
const panes = {
  'pane-overview': 'adminOverview',
  'pane-features': 'features',
  'pane-evidence-config': 'sources',
  'pane-agents': 'agents',
  'pane-integrations': 'integrations',
  'pane-framework-editor': 'frameworks',
  'pane-ingest': 'scheduling',
  'pane-diary': 'diary',
  'pane-retention': 'retention',
  'pane-users': 'identity',
  'pane-groups': 'identity',
  'pane-remap': 'mapping',
  'pane-audit': 'auditTrail',
};
const own = (map, key) => (Object.hasOwn(map, key) ? map[key] : null);
export function resolveHelp(trigger) {
  let key = trigger.dataset.helpTopic;
  // The navigation bar adds the page's Help link. Every page with one names
  // itself in `pages`, and the admin page always has one of `panes` active;
  // context-help-launch-and-page-topics.test.mjs holds both.
  if (key === 'page') {
    const page = document.body.dataset.page;
    if (page === 'admin')
      key = own(panes, document.querySelector('#adminTabContent > .tab-pane.active').id);
    else {
      key = activeTabTopic() || own(paths, location.pathname) || own(pages, page);
    }
  }
  if (key === 'sources' && document.querySelector('#hub-mapping[aria-selected="true"]'))
    key = 'mapping';
  const topic = own(topics, key) || topics.start;
  const source = trigger.closest('[data-help-source]')?.dataset.helpSource;
  const guide = own(sourceGuides, source);
  return {
    title: topic[0],
    url: '/help/' + topic[1],
    summary: topic[2],
    action: topic[3],
    guide: guide ? { title: guide[0], url: '/help/administrator-' + guide[1] + '.html' } : null,
  };
}

let active;
export function openContextHelp(trigger) {
  if (active?.open) return;
  const topic = resolveHelp(trigger);
  const dialog = document.createElement('dialog');
  dialog.className = 'keen-help-drawer';
  dialog.setAttribute('aria-labelledby', 'keen-help-title');
  const element = (tag, text, className) => {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const close = element('button', 'Close', 'btn btn-outline-secondary btn-sm');
  close.type = 'button';
  close.autofocus = true;
  close.addEventListener('click', () => dialog.close());
  const header = element('div', '', 'd-flex align-items-center justify-content-between gap-3 mb-4');
  header.append(element('span', 'Keen · Page help', 'small text-secondary'), close);
  const title = element('h2', topic.title, 'h4');
  title.id = 'keen-help-title';
  const links = element('div', '', 'd-grid gap-2 mt-4');
  for (const [text, href] of [
    [
      topic.guide ? topic.guide.title + ' setup guide ↗' : 'Go to docs ↗',
      topic.guide?.url || topic.url,
    ],
    ['Browse all Help ↗', '/help/'],
  ]) {
    const link = element('a', text, 'btn btn-outline-primary');
    link.href = href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    links.append(link);
  }
  dialog.append(
    header,
    title,
    element('p', topic.summary),
    element('h3', 'Before you continue', 'keen-help-section-title'),
    element('p', topic.action),
    links,
    element(
      'p',
      'Guides open in a new tab so you can keep your place here.',
      'small text-secondary mt-3',
    ),
  );
  dialog.addEventListener(
    'close',
    () => {
      dialog.remove();
      active = null;
      if (trigger.isConnected) trigger.focus();
    },
    { once: true },
  );
  document.body.append(dialog);
  active = dialog;
  dialog.showModal();
}
