/** 理卷 · Folio 原生 ES 模块主入口（零构建步骤）。 */

import './js/dom.js'
import './js/state.js'
import { toast } from './js/ui.js'
import './js/api.js'
import { restoreJobs } from './js/jobs.js'
import './js/cases.js'
import './js/directory.js'
import './js/manage.js'
import './js/viewer.js'
import './js/inspector.js'
import './js/facts.js'
import './js/pending_drawer.js'
import './js/deliverables.js'
import './js/issues.js'
import { initCustomSelects } from './js/select.js'
import { route } from './js/events.js'

initCustomSelects()
restoreJobs()
route().catch((e) => {
  toast(e.message)
  location.hash = 'cases'
})
