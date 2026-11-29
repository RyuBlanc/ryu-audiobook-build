from __future__ import annotations

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class LiveCharacterStudioContracts(unittest.TestCase):
    def test_character_studio_starts_without_fabricated_demo_cast(self):
        html = (ROOT / "assets/frontend/ryu_audiobook_premium_v2.html").read_text(encoding="utf-8")
        start = html.index('<section class="page" id="characters">')
        end = html.index('<section class="page" id="pronunciation"', start)
        section = html[start:end]

        for fake_value in (
            'id="charFoundMetric">23',
            'id="charAssignedMetric">20',
            'id="charReviewMetric">3',
            'id="charReadyMetric">87%',
            'id="assignedCountBadge">5 voices',
            'Rimuru Tempest',
            'Anime Hero',
            'data-ai-line="ai1"',
            '18 of 23 reviewed',
        ):
            self.assertNotIn(fake_value, section)

        self.assertIn('id="manualChapterList"', section)
        self.assertIn("Loading chapter data", section)
        self.assertIn("Loading chapter text", section)
        self.assertIn("Character Studio is rendered and persisted by premium_v2_backend_adapter.js", html)

    def test_source_backed_suggestions_and_exact_span_assignment_are_persisted(self):
        host = (ROOT / "app/ui/premium_v2_host.py").read_text(encoding="utf-8")
        for command in (
            '"character.dialogue.suggestions.list": self._character_dialogue_suggestions_list',
            '"character.dialogue.suggestion.skip": self._character_dialogue_suggestion_skip',
            '"character.create": self._character_create',
        ):
            self.assertIn(command, host)
        self.assertIn('state["character_dialogue_suggestions"] = suggestions', host)
        worker_start = host.index("    def _character_worker(self, job_id: str, project) -> None:")
        worker_end = host.index("\n    def ", worker_start + 1)
        worker = host[worker_start:worker_end]
        self.assertIn('previous_dialogue_suggestions = state.get("character_dialogue_suggestions") or []', worker)
        self.assertIn('previous_dialogue_skips = state.get("character_dialogue_skips") or []', worker)
        self.assertIn('state["character_dialogue_skips"] = retain_current_dialogue_skips(', worker)
        self.assertNotIn('state["character_dialogue_skips"] = []', worker)
        self.assertIn("if exact_text != dialogue_text", host)
        self.assertIn('item["start"] < end and item["end"] > start', host)
        self.assertIn('"series": series', host)
        self.assertIn('"saved": True, "series": series', host)
        self.assertIn("grouped.setdefault(series, []).append(normalized)", host)

    def test_character_studio_uses_live_chapters_series_profiles_and_real_ai_review(self):
        adapter = (ROOT / "assets/frontend/premium_v2_backend_adapter.js").read_text(encoding="utf-8")
        for token in (
            "function renderCharacterStudioLive()",
            "async function refreshCharacterDialogueSuggestions()",
            "function characterDialogueRowsForChapter(chapter)",
            "function characterVoiceAssignments(name, series)",
            "function ensureAssignedAudioProfileControls()",
            "data-live-profile=",
            "async function saveManualCharacterAndAssign()",
            "async function testSelectedCharacterVoice()",
            "function renderAiChapterDocument()",
            "async function openAiCharacterReview(item)",
            "async function acceptHighConfidenceDialogues()",
            "async function skipCurrentDialogueSuggestion()",
            "if (changedProject)",
            "character.dialogue.suggestions.list",
            "character.dialogue.suggestion.skip",
            "Preview shorter than requested",
            "performance_target_met",
        ):
            self.assertIn(token, adapter)
        self.assertIn("No Assigned Cast yet", adapter)
        self.assertIn("const candidateSeries = String(linked?.series || hintedSeries || activeCharacterProjectSeries());", adapter)
        self.assertIn("Saved / manually created characters", adapter)
        self.assertIn(".ai-sentence.unassigned", adapter)
        self.assertIn(".ai-sentence.review", adapter)
        self.assertIn(".ai-sentence.confirmed", adapter)


    def test_assigned_cast_statistics_use_saved_provenance_and_distinct_chapters(self):
        adapter = (ROOT / "assets/frontend/premium_v2_backend_adapter.js").read_text(encoding="utf-8")
        html = (ROOT / "assets/frontend/ryu_audiobook_premium_v2.html").read_text(encoding="utf-8")
        self.assertIn("aiAssigned / dialogueLines", adapter)
        self.assertIn("sourceKind === 'ai'", adapter)
        self.assertIn("const chapterSet = new Set()", adapter)
        self.assertIn("characterVoiceAssignments(selected.name, seriesValue)", adapter)
        self.assertIn("aiAssignedNode.textContent = String(assignments.aiAssignedPercent) + '%';", adapter)
        self.assertIn('<b id="assignedConfidence">—</b><span>AI Assigned</span>', html)
        assigned_summary = html[html.index('id="assignedVoiceName"'):html.index('id="assignedQuotes"')]
        self.assertIn('<span>AI Assigned</span>', assigned_summary)
        self.assertNotIn('<span>Confidence</span>', assigned_summary)

    def test_assigned_cast_uses_series_identity_and_requires_selected_dialogue_for_audition(self):
        adapter = (ROOT / "assets/frontend/premium_v2_backend_adapter.js").read_text(encoding="utf-8")
        self.assertIn("button.dataset.characterSeries", adapter)
        self.assertIn("window.ryuPremiumSelectedCharacterSeries = button.dataset.characterSeries", adapter)
        self.assertIn("#characters #assignedQuotes [data-assigned-dialogue-key]", adapter)
        self.assertIn("window.ryuPremiumSelectedAssignedDialogueKey = button.dataset.assignedDialogueKey || ''", adapter)
        self.assertIn("const c = selectedCharacterRow()", adapter)
        self.assertIn("original_series:characterSeries(current)", adapter)
        self.assertIn("Select a saved dialogue row in the Assigned Cast inspector before testing voice.", adapter)
        self.assertIn("await previewSavedVoice(profile, String(selected.text || ''), current.name, {routeCharacterCast:false});", adapter)
        shared_start = adapter.index("async function assignPassageToCharacters(")
        assignment_start = adapter.index("async function assignPassageToCharacter(", shared_start)
        assignment_end = adapter.index("async function saveManualCharacterAndAssign()", assignment_start)
        shared_assignment = adapter[shared_start:assignment_start]
        single_assignment = adapter[assignment_start:assignment_end]
        self.assertIn("return assignPassageToCharacters([", single_assignment)
        self.assertIn("dialogue_text:dialogueText,speakers,series,chapter_number:chapterNumber,start,end", shared_assignment)
        self.assertIn("mode:speakers.length > 1 ? 'chorus' : 'single'", shared_assignment)
        self.assertIn("series:String(preferredSeries || '').trim()", single_assignment)
        self.assertNotIn("      chapter_number, start, end, mode:'single'", shared_assignment)
        self.assertNotIn("const dialogue = selected || savedPassages[0]", adapter)

    def test_ambiguous_character_name_lookup_requires_series_instead_of_first_match(self):
        adapter = (ROOT / "assets/frontend/premium_v2_backend_adapter.js").read_text(encoding="utf-8")
        self.assertIn("const scoped = matches.filter(item => characterSeries(item).toLowerCase() === seriesKey)", adapter)
        self.assertIn("return scoped.length === 1 ? scoped[0] : null", adapter)
        self.assertIn("return matches.length === 1 ? matches[0] : null", adapter)
        self.assertIn("characterRowForName(canonical, requestedSeries)", adapter)
        self.assertIn("characterRowForName(result?.character?.name || canonical, createdSeries)", adapter)
        self.assertIn("characterRowForName(result?.character?.name || name, series)", adapter)
        self.assertIn("const current = selectedCharacterRow()", adapter)

    def test_voice_profile_preview_selection_survives_inspector_rerender_until_explicit_save(self):
        adapter = (ROOT / "assets/frontend/premium_v2_backend_adapter.js").read_text(encoding="utf-8")
        self.assertIn("const currentCharacterKey = currentCharacter", adapter)
        self.assertIn("select.dataset.characterKey !== currentCharacterKey", adapter)
        self.assertIn("select.dataset.selectionInitialized !== '1' || !previousStillAvailable", adapter)
        self.assertIn("String($('assignedAudioProfile')?.value ?? profileName)", adapter)
        self.assertIn("String($('assignedAudioProfile')?.value ?? current.voice_profile ?? '')", adapter)
        self.assertIn("else if (select.dataset.characterKey !== currentCharacterKey ||", adapter)
        self.assertIn("!options.some(item => item[0] === select.value)", adapter)
        self.assertIn("select.value = options.some(item => item[0] === current) ? current : ''", adapter)
        self.assertIn("select.onchange = () => {", adapter)
        self.assertIn("renderCharacterInspector();", adapter)

    def test_ai_and_manual_assignments_keep_distinct_full_row_styles_in_both_chapter_views(self):
        adapter = (ROOT / "assets/frontend/premium_v2_backend_adapter.js").read_text(encoding="utf-8")
        self.assertIn("assignmentSource:assignment", adapter)
        self.assertIn("row.assignmentSource === 'ai' ? ' is-assigned-ai' : (row.assignmentSource === 'outsourced' ? ' is-assigned-outsourced' : ' is-assigned-manual')", adapter)
        self.assertIn(".ryu-live-passage.is-assigned-outsourced", adapter)
        self.assertIn(".ai-sentence.confirmed-outsourced", adapter)
        self.assertIn("Outsourced: ", adapter)
        self.assertIn("klass += ' confirmed confirmed-' + sourceKind", adapter)
        self.assertIn("AI-assigned: ", adapter)
        self.assertIn("Manually assigned: ", adapter)
        self.assertIn(".ryu-live-passage.is-assigned-ai", adapter)
        self.assertIn(".ryu-live-passage.is-assigned-manual", adapter)
        self.assertIn(".ai-sentence.confirmed-ai", adapter)
        self.assertIn(".ai-sentence.confirmed-manual", adapter)
        self.assertIn(".ai-sentence.confirmed-ai.active", adapter)
        self.assertIn(".ai-sentence.confirmed-manual.active", adapter)
        self.assertIn("row.assignmentSource", adapter)

    def test_assigned_cast_statistics_exclude_invalid_spans_and_ambiguous_legacy_series(self):
        adapter = (ROOT / "assets/frontend/premium_v2_backend_adapter.js").read_text(encoding="utf-8")
        aggregation = adapter[
            adapter.index("function characterVoiceAssignments(name, series)"):
            adapter.index("function renderCharacterInspector()")
        ]
        self.assertIn("activeCharacterProjectSeries()", aggregation)
        self.assertIn("Number.isInteger(start) || !Number.isInteger(end)", aggregation)
        self.assertIn("start < 0 || end <= start || end > source.length", aggregation)
        self.assertIn("assignment.text && String(assignment.text) !== text", aggregation)
        self.assertIn("ambiguousLegacyIdentity", aggregation)
        self.assertIn("if (ambiguousLegacyIdentity) continue", aggregation)
        self.assertIn("const dialogueLines = passages.length", aggregation)
        self.assertIn("Math.round(aiAssigned / dialogueLines * 100)", aggregation)

    def test_assignment_popup_preserves_full_source_passage_and_repositions_after_live_choices(self):
        adapter = (ROOT / "assets/frontend/premium_v2_backend_adapter.js").read_text(encoding="utf-8")
        self.assertIn("function positionCharacterAssignmentPopover(popover, x, y)", adapter)
        self.assertIn("positionCharacterAssignmentPopover(popover, x, y);", adapter)
        self.assertIn("if ($('selectedTextPreview')) $('selectedTextPreview').textContent = String(passage.text);", adapter)
        self.assertNotIn("String(passage.text).slice(0, 120)", adapter)
        self.assertIn("#characterAssignPopover .popover-head b{display:block", adapter)
        self.assertIn("overflow-wrap:anywhere", adapter)

    def test_series_identity_flows_through_analysis_ui_assignment_and_learning(self):
        host = (ROOT / "app/ui/premium_v2_host.py").read_text(encoding="utf-8")
        adapter = (ROOT / "assets/frontend/premium_v2_backend_adapter.js").read_text(encoding="utf-8")
        learning = (ROOT / "app/chapters/character_learning.py").read_text(encoding="utf-8")
        self.assertIn('learning_examples.extend(load_learning_examples(learning_series))', host)
        self.assertIn('last_speaker_series=continuity_series', host)
        self.assertIn('last_speaker_series: str = ""', learning)
        self.assertIn('candidate_series = _series_key(str(item.get("series") or ""))', learning)
        self.assertIn('"series": str(item.get("series") or "")', learning)
        self.assertIn('series:characterSeries(character)', adapter)
        self.assertIn('const hintedSeries = String(candidate.series || \'\').trim();', adapter)
        self.assertIn("row.name.toLowerCase() + '::' + row.series.toLowerCase()", adapter)
        self.assertIn('candidateSeries.toLowerCase() === String(item.assignmentSeries).toLowerCase()', adapter)
        self.assertIn('const ambiguousSeriesMatch = (row.suggestions || []).slice(1).some(other => {', adapter)
        self.assertIn('if (ambiguousSeriesMatch) { skipped++; continue; }', adapter)

    def test_selected_character_audition_uses_shared_premium_voice_preview_service(self):
        adapter = (ROOT / "assets/frontend/premium_v2_backend_adapter.js").read_text(encoding="utf-8")
        character_start = adapter.index("async function testSelectedCharacterVoice()")
        character_end = adapter.index("function installCharacterStudioHandlers()", character_start)
        character_audition = adapter[character_start:character_end]
        self.assertIn("window.__ryuPreviewSavedProfile", character_audition)
        self.assertIn("await previewSavedVoice(profile,", character_audition)
        self.assertIn("window.__ryuPreviewSavedProfile = previewSavedProfile", adapter)
        self.assertIn("call('voice.preview', payload)", adapter)
        self.assertIn("await previewAudio.play()", adapter)

    def test_character_library_bootstrap_uses_supported_registry_path_keyword(self):
        host = (ROOT / "app/ui/premium_v2_host.py").read_text(encoding="utf-8")
        sync_start = host.index("    def _sync_saved_cast(")
        sync_end = host.index("    def _character_library_bootstrap(", sync_start)
        sync_method = host[sync_start:sync_end]
        self.assertIn("sync_reusable_characters(", sync_method)
        self.assertIn("path=registry_path", sync_method)
        self.assertNotIn("registry_path=registry_path", sync_method)

    def test_qwen_design_preview_uses_production_identity_locked_voice_path(self):
        provider = (ROOT / "app/tts/providers/qwen_character.py").read_text(encoding="utf-8")
        worker = (ROOT / "app/tts/qwen_character_worker.py").read_text(encoding="utf-8")
        preview = (ROOT / "app/tts/preview.py").read_text(encoding="utf-8")
        host = (ROOT / "app/ui/premium_v2_host.py").read_text(encoding="utf-8")
        voice_page = (ROOT / "app/ui/voice_page.py").read_text(encoding="utf-8")
        voice_preview_start = voice_page.index("    def preview(self) -> None:")
        voice_preview_end = voice_page.index("\n    def ", voice_preview_start + 10)
        voice_preview = voice_page[voice_preview_start:voice_preview_end]

        self.assertIn('if self.qwen_mode in {"design", "design-preview"}:', provider)
        self.assertIn("self.model_kind = best_voice_design_kind()", provider)
        # Keep the legacy one-pass worker task, but the saved Voice Studio
        # audition must use the same profile and anchor lock as production.
        self.assertIn('elif active_task == "design-preview" and model is None:', worker)
        self.assertIn('elif active_task == "design-preview":', worker)
        self.assertIn("_generate_design_preview(model, request, output)", worker)
        self.assertIn('if active_task == "design":', worker)
        self.assertIn("lock_design_identity(request)", worker)
        self.assertIn('_generate_design_locked(model, locked_clone_prompts, request, output)', worker)
        self.assertNotIn('preview_profile.qwen_mode = "design-preview"', host)
        self.assertIn("qwen_model_kinds_for_preference(", voice_preview)
        self.assertIn("model_installed(clone_kind)", voice_preview)
        self.assertIn("best_long_form_clone_kind()", voice_preview)
        self.assertIn("preview_profile = profile", voice_preview)
        self.assertNotIn("preview_profile = replace(", voice_preview)
        self.assertNotIn('qwen_mode="design-preview"', voice_preview)
        self.assertIn("provider, voice = provider_from_profile(profile)", host)
        self.assertIn('qwen_mode in {"design", "design-preview"}', preview)
        self.assertIn('"provider_setup_seconds": provider_setup_seconds', host)
        self.assertIn('"synthesis_seconds": synthesis_seconds', host)
        self.assertIn('"total_seconds": total_seconds', host)
        self.assertIn('"real_time_factor": real_time_factor', host)


    def test_assigned_cast_statistics_behaviorally_validate_saved_provenance_aliases_and_series(self):
        import json
        import shutil
        import subprocess

        node = shutil.which("node")
        self.assertIsNotNone(node, "Node.js is required for the live Assigned Cast behavior test.")
        adapter = (ROOT / "assets/frontend/premium_v2_backend_adapter.js").read_text(encoding="utf-8")
        start = adapter.index("function characterVoiceAssignments(name, series) {")
        end = adapter.index("function renderCharacterInspector()", start)
        function_source = adapter[start:end]
        harness = r"""
const characters = [
  {name:"Mira", aliases:["Miri"], series:"Series A"},
  {name:"Mira B", aliases:["Mira"], series:"Series B"}
];
function characterCanonical(item) { return String(item && (item.name || item.primary_name) || "").trim(); }
function characterAliases(item) { return Array.isArray(item && item.aliases) ? item.aliases.map(String) : []; }
function librarySeriesName(item) { return String(item && item.series || ""); }
function activeCharacterProjectSeries() { return ""; }
function characterSeries(item) { return librarySeriesName(item || {}) || activeCharacterProjectSeries() || "Unassigned series"; }
function characterRowForName(name, series) {
  const key = String(name || "").trim().toLowerCase();
  const seriesKey = String(series || "").trim().toLowerCase();
  const matches = characters.filter(item => characterCanonical(item).toLowerCase() === key ||
    characterAliases(item).some(alias => alias.toLowerCase() === key));
  const scoped = matches.filter(item => characterSeries(item).toLowerCase() === seriesKey);
  return scoped.length === 1 ? scoped[0] : null;
}
function characterAssignmentsFor(chapter) {
  return Array.isArray(chapter.dialogue_assignments) ? chapter.dialogue_assignments : [];
}
function record(sourceText, passage, speaker, source, series) {
  const start = sourceText.indexOf(passage);
  return {start, end:start + passage.length, text:passage, speaker, speakers:[speaker], source, series};
}
const firstText = "Mira speaks. Miri replies. Mira repeats. Ren speaks. Stale line. Ambiguous line. Other series line. Unknown source.";
const firstAssignments = [
  record(firstText, "Mira speaks.", "Mira", "manual", "Series A"),
  record(firstText, "Mira speaks.", "Mira", "manual", "Series A"),
  record(firstText, "Miri replies.", "Miri", "ai", "Series A"),
  record(firstText, "Mira repeats.", "Mira", "ai-analyzed", "Series A"),
  record(firstText, "Ren speaks.", "Ren", "manual", "Series A"),
  Object.assign(record(firstText, "Stale line.", "Mira", "manual", "Series A"), {text:"stale source"}),
  record(firstText, "Ambiguous line.", "Mira", "manual", ""),
  record(firstText, "Other series line.", "Mira", "manual", "Series B"),
  record(firstText, "Unknown source.", "Mira", "", "Series A")
];
const secondText = "Mira returns.";
const chapters = [
  {number:1, text:firstText, dialogue_assignments:firstAssignments},
  {number:2, text:secondText, dialogue_assignments:[record(secondText, "Mira returns.", "Miri", "ai_analyzed", "Series A")]}
];
"""
        script = harness + "\n" + function_source + r"""
const result = characterVoiceAssignments("Mira", "Series A");
process.stdout.write(JSON.stringify(result));
"""
        completed = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(result["dialogueLines"], 5)
        self.assertEqual(result["chapters"], [1, 2])
        self.assertEqual(result["aiAssignedLines"], 3)
        self.assertEqual(result["manualAssignedLines"], 1)
        self.assertEqual(result["sourceUnavailableLines"], 1)
        self.assertEqual(result["aiAssignedPercent"], 60)
        self.assertEqual([row["source"] for row in result["passages"]], ["manual", "ai", "ai", "unknown", "ai"])


if __name__ == "__main__":
    unittest.main()

    def test_ai_review_queue_keeps_chapter_filters_fixed_and_content_panes_scrollable(self):
        adapter = (ROOT / "assets/frontend/premium_v2_backend_adapter.js").read_text(encoding="utf-8")
        for token in (
            'class="ryu-ai-chapter-controls"',
            'class="ryu-ai-chapter-list" data-ai-chapter-list',
            'data-ai-chapter-filter',
            'data-ai-chapter-status-filter',
            "chapterNav.querySelector('[data-ai-chapter-list]')?.scrollTop || 0",
            "chapterNav.querySelector('[data-ai-chapter-list]').scrollTop = priorScroll",
            "chapterNav.addEventListener('input'",
            "chapterNav.addEventListener('change'",
            "chapterNav.addEventListener('click'",
            "ryu-ai-passage-list-heading",
            "#characters .ryu-ai-chapter-list",
            "min-height:250px",
            "#characters .ai-queue-panel>.ai-queue",
            "#characters .ai-story>.ai-document",
            "overflow-y:auto",
            "height:clamp(620px,78vh,1100px)",
        ):
            self.assertIn(token, adapter)
