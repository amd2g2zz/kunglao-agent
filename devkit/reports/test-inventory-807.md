# Test inventory — bloat classification

Generated 2026-12-17T10:13:51+00:00 by `scripts/test_inventory.py` (DESCRIBE-ONLY).

| metric | value |
|---|---|
| test files | 979 |
| test functions | 14474 |
| mock_shape_only candidates | 0 |
| generated_golden candidates | 34 |
| dead_code_pin candidates | 26 |
| param_redundant candidates | 36 |

Candidates are HEURISTIC — every deletion requires manual verification + GitNexus dead-code cross-check (method contract).

## generated_golden (34)

| file | test | line | detail |
|---|---|---|---|
| tests/test_artifact_demolition_1182.py | `test_manifests_and_reference_pins_drop_the_deleted_paths` | 131 | pins regenerated artifact: deploy-manifest.yaml |
| tests/test_canonical_chain_752.py | `test_upgrade_rewires_stale_refs_and_reports` | 481 | pins regenerated artifact: .claude/scripts/ |
| tests/test_dedup_319.py | `test_single_tracked_precommit_gate` | 77 | pins regenerated artifact: .claude/hooks/ |
| tests/test_dedup_319.py | `test_no_reference_to_legacy_precommit_path` | 93 | pins regenerated artifact: .claude/hooks/ |
| tests/test_deploy_closure_810.py | `test_data_assets_deployed` | 41 | pins regenerated artifact: _INDEX.ext.yaml |
| tests/test_deploy_closure_810.py | `test_completeness_report` | 75 | pins regenerated artifact: .claude/scripts/ |
| tests/test_deploy_closure_810.py | `test_activation_writes_env_incident_on_incomplete` | 94 | pins regenerated artifact: .claude/scripts/ |
| tests/test_deploy_inversion_783.py | `test_register_invokes_ws_local_when_copies_materialized` | 29 | pins regenerated artifact: .claude/hooks/ |
| tests/test_deploy_lifecycle_783.py | `test_manifest_digest_matches_yaml_contract_and_is_order_stable` | 148 | pins regenerated artifact: deploy-manifest.yaml |
| tests/test_deploy_lifecycle_783.py | `test_lifecycle_init_drift_upgrade_current` | 391 | pins regenerated artifact: .claude/hooks/ |
| tests/test_deploy_local_783.py | `test_deploy_local_e2e` | 27 | pins regenerated artifact: .claude/hooks/ |
| tests/test_ext_index.py | `TestShippedExtIndex.test_index_file_exists` | 75 | pins regenerated artifact: _INDEX.ext.yaml |
| tests/test_ext_index.py | `TestExtScan.test_check_detects_stale_index` | 212 | pins regenerated artifact: _INDEX.ext.yaml |
| tests/test_ext_index.py | `TestExtScan.test_check_non_utf8_tampered_index_exits_clean` | 224 | pins regenerated artifact: _INDEX.ext.yaml |
| tests/test_ext_index.py | `TestIndexToolNamesExt.test_fail_closed_on_broken_ext_yaml` | 418 | pins regenerated artifact: _INDEX.ext.yaml |
| tests/test_ext_index.py | `TestMcpWiring.test_committed_repo_index_stays_environment_free` | 562 | pins regenerated artifact: _INDEX.ext.yaml |
| tests/test_function_kg_530.py | `test_ext_index_no_longer_enumerates_function_kg` | 48 | pins regenerated artifact: _INDEX.ext.yaml |
| tests/test_gc_harness_735.py | `test_deploy_manifest_does_not_clear_liveness` | 234 | pins regenerated artifact: deploy-manifest.yaml |
| tests/test_gc_harness_735.py | `test_keepalive_attribution_excludes_the_wrong_witnesses` | 340 | pins regenerated artifact: deploy-manifest.yaml |
| tests/test_harness_common_863g.py | `test_scan_target_excludes_sibling_worktrees_and_deployed_scaffolds` | 176 | pins regenerated artifact: .claude/scripts/ |
| tests/test_init_deploy_env.py | `test_l2_core_agents_deployed` | 149 | pins regenerated artifact: .claude/agents/ |
| tests/test_mcp_env_e2e.py | `test_mock_mcp_face_artifact_to_evidence_e2e` | 85 | pins regenerated artifact: _INDEX.ext.yaml |
| tests/test_project_skill_deploy_1002.py | `test_deep_install_refs_map_to_the_runtime_surface` | 151 | pins regenerated artifact: .claude/scripts/ |
| tests/test_statusline_assembly_212.py | `TestDeployedDataPlane.test_init_deploys_snapshot_script_with_manifest_sha` | 234 | pins regenerated artifact: deploy-manifest.yaml |
| tests/test_statusline_assembly_212.py | `TestDeployedDataPlane.test_hook_invokes_the_deployed_copy` | 263 | pins regenerated artifact: .claude/scripts/ |
| tests/test_statusline_v2_142.py | `TestStatuslineRegistration142.test_deploy_manifest_carries_the_renderer` | 633 | pins regenerated artifact: .claude/scripts/ |
| tests/test_statusline_v2_142.py | `TestStatuslineRegistration142.test_committed_manifest_matches_build_entries` | 641 | pins regenerated artifact: deploy-manifest.yaml |
| tests/test_subagent_injection.py | `TestExtNameResolution.test_broken_ext_yaml_keeps_internal_names` | 480 | pins regenerated artifact: _INDEX.ext.yaml |
| tests/test_subagent_injection.py | `TestExtNameResolution.test_real_repo_ext_citations_resolve` | 487 | pins regenerated artifact: _INDEX.ext.yaml |
| tests/test_upgrade_016_sweep.py | `test_hook_wiring_runs_in_framework_env` | 568 | pins regenerated artifact: .claude/hooks/ |
| tests/test_upgrade_rc5_agents_retire.py | `TestSweep.test_manifest_declared_name_is_never_removed` | 129 | pins regenerated artifact: .claude/agents/ |
| tests/test_upgrade_transaction_774.py | `test_prune_removes_planted_orphan_git_restorable` | 215 | pins regenerated artifact: .claude/hooks/ |
| tests/test_v012_milestone_audit.py | `test_no_legacy_precommit_reference` | 51 | pins regenerated artifact: .claude/hooks/ |
| tests/test_ws_layout_delegation_863c.py | `test_scan_target_excludes_sibling_worktrees_and_deployed_scaffolds` | 88 | pins regenerated artifact: .claude/scripts/ |

## dead_code_pin (26)

| file | test | line | detail |
|---|---|---|---|
| tests/test_climb4_acceptance_receipt_pins_818.py | `TestAcceptanceOrchestrator.test_progress_bar_renders_ascii` | 45 | dead subjects: _progress |
| tests/test_climb4_eval_release_render_pins_818.py | `TestRungDispatch.test_unknown_rung_refuses_with_the_valid_list` | 36 | dead subjects: render_release |
| tests/test_climb4_eval_release_render_pins_818.py | `TestRungDispatch.test_l0_is_readable_with_the_plain_digest_core` | 40 | dead subjects: render_release |
| tests/test_climb4_eval_release_render_pins_818.py | `TestRungDispatch.test_l1_carries_decoys_and_hex_ids_without_comments` | 47 | dead subjects: render_release |
| tests/test_climb4_eval_release_render_pins_818.py | `TestSeamFaces.test_every_release_artifact_carries_its_seam` | 87 | dead subjects: render_release |
| tests/test_climb4_query_reformulation_pins_818.py | `TestPrimitives.test_baseline_terms_are_the_token_and_its_words` | 33 | dead subjects: fragment_baseline_terms |
| tests/test_dispatch_executor_773.py | `test_w1_compiler_arms_one_case_per_question` | 179 | dead subjects: compile_cases |
| tests/test_dispatch_executor_773.py | `test_w1_compiler_refuses_blank_anchors` | 200 | dead subjects: compile_cases |
| tests/test_distill_schema_365.py | `TestBlockLint.test_json_schema_covers_field_table` | 107 | dead subjects: json_schema |
| tests/test_distill_schema_365.py | `TestEpisodeProjection.test_item_from_episode` | 132 | dead subjects: item_from_episode |
| tests/test_hook_battery_registry_805.py | `TestFingerprintJoin.test_every_registered_face_joins_a_real_fingerprint` | 211 | dead subjects: coverage_audit |
| tests/test_hypothesis_view_584.py | `test_view_projects_the_seven_field_shape` | 59 | unwired modules: hypothesis_view |
| tests/test_hypothesis_view_584.py | `test_facts_without_uncertainty_are_invisible` | 81 | unwired modules: hypothesis_view |
| tests/test_hypothesis_view_584.py | `test_view_is_read_only_over_the_workspace` | 91 | unwired modules: hypothesis_view |
| tests/test_hypothesis_view_584.py | `test_human_face_names_identity_and_counter` | 105 | unwired modules: hypothesis_view |
| tests/test_hypothesis_view_584.py | `test_empty_workspace_yields_empty_view` | 115 | unwired modules: hypothesis_view |
| tests/test_hypothesis_view_584.py | `test_view_output_carries_schema_rev` | 123 | unwired modules: hypothesis_view |
| tests/test_lane_profile_791.py | `TestLaneProfileRegistry.test_capability_vocabulary_includes_device_root` | 84 | dead subjects: lane_capabilities |
| tests/test_planner_handler_1130.py | `TestDetectorGrid.test_a8_any_zero_is_fail_loud` | 524 | dead subjects: spine_liveness_assert |
| tests/test_render_rl_visuals_818.py | `test_cycle_post_pass_adds_win_and_decays_loser` | 43 | dead subjects: cycle_post |
| tests/test_render_rl_visuals_818.py | `test_cycle_post_fail_banks_the_loss` | 54 | dead subjects: cycle_post |
| tests/test_render_rl_visuals_818.py | `test_draw_samples_designated_winner_is_max` | 62 | dead subjects: draw_samples |
| tests/test_state_anchor_measured_818.py | `test_anchor_outcome_rows_are_events_never_snapshots` | 85 | dead subjects: build_anchor_payload |
| tests/test_state_anchor_measured_818.py | `test_payload_shape_round_decision_open_ids` | 159 | dead subjects: build_anchor_payload |
| tests/test_supply_hypothesis_794.py | `test_mint_modules_stay_off_the_writer_offender_list` | 189 | dead subjects: writer_scan_offenders |
| tests/test_web_chain_793.py | `TestLaneProfileJoin.test_web_capabilities_carry_the_chain_supplies` | 224 | dead subjects: lane_capabilities |

## param_redundant (36)

| file | test | line | detail |
|---|---|---|---|
| tests/test_blocker_evidence_gate_340.py | `TestEnvAttributionEvidenceGate.test_every_pattern_phrasing_rejected_without_evidence` | 139 | 9 cases, branch-free, 1 assert(s) |
| tests/test_completion_gate.py | `test_agent_identifiers_all_rejected` | 186 | 14 cases, branch-free, 1 assert(s) |
| tests/test_decision_context_slice.py | `test_build_slice_refuses_invalid_claim_names_loudly` | 482 | 7 cases, branch-free, 0 assert(s) |
| tests/test_distill_schema_365.py | `TestBlockLint.test_bad_fields_are_red` | 83 | 6 cases, branch-free, 1 assert(s) |
| tests/test_dynamic_channel_698.py | `test_channel_enum_known_values` | 93 | 7 cases, branch-free, 1 assert(s) |
| tests/test_eval_matrix_ws5.py | `test_malformed_registry_refuses` | 211 | 7 cases, branch-free, 0 assert(s) |
| tests/test_lint_facts_532.py | `test_index_row_shape` | 150 | 7 cases, branch-free, 1 assert(s) |
| tests/test_model_contract_824.py | `TestEpisodeSchema.test_bad_fields_are_red` | 113 | 7 cases, branch-free, 1 assert(s) |
| tests/test_probe_features_581.py | `TestEntropyTokens.test_fixed_edge_bands` | 93 | 9 cases, branch-free, 1 assert(s) |
| tests/test_probe_features_581.py | `TestConstantDensityTokens.test_fixed_edge_density_bands` | 127 | 7 cases, branch-free, 1 assert(s) |
| tests/test_probe_features_581.py | `TestFeatureTableAdditiveBump.test_malformed_floss_face_rejected` | 236 | 7 cases, branch-free, 1 assert(s) |
| tests/test_reproduction_oracle_248.py | `test_generation_language_is_detected` | 42 | 7 cases, branch-free, 1 assert(s) |
| tests/test_rl_v2_action_params_924.py | `test_slots_out_of_range_refused` | 175 | 7 cases, branch-free, 0 assert(s) |
| tests/test_rl_v2_channel_pins_904.py | `test_fail_closed_rejects` | 117 | 7 cases, branch-free, 0 assert(s) |
| tests/test_rl_v2_core_types_878.py | `test_parse_action_reject_pins` | 116 | 14 cases, branch-free, 0 assert(s) |
| tests/test_rl_v2_distill_action_938.py | `test_distill_max_depth_rails_refuse` | 193 | 7 cases, branch-free, 1 assert(s) |
| tests/test_rl_v2_distill_action_938.py | `test_distill_budget_scale_rails_refuse` | 231 | 6 cases, branch-free, 1 assert(s) |
| tests/test_rl_v2_terminator_882.py | `test_check_rejects_garbage_coverage` | 299 | 6 cases, branch-free, 0 assert(s) |
| tests/test_rl_v2_terminator_882.py | `test_check_rejects_garbage_scalars` | 314 | 6 cases, branch-free, 0 assert(s) |
| tests/test_rl_v2_terminator_882.py | `test_check_rejects_garbage_rows` | 332 | 6 cases, branch-free, 0 assert(s) |
| tests/test_rl_v2_terminator_882.py | `test_watchdog_deadline_reject_pins` | 352 | 13 cases, branch-free, 0 assert(s) |
| tests/test_rl_v2_terminator_882.py | `test_watchdog_check_reject_pins` | 372 | 8 cases, branch-free, 0 assert(s) |
| tests/test_rl_v2_worker_885.py | `test_spawn_rejects_structural_garbage` | 158 | 19 cases, branch-free, 0 assert(s) |
| tests/test_rl_v2_worker_885.py | `test_brief_rejects_structural_garbage` | 245 | 12 cases, branch-free, 0 assert(s) |
| tests/test_rl_v2_worker_885.py | `test_capture_boundary_rejects_structural_garbage` | 318 | 8 cases, branch-free, 0 assert(s) |
| tests/test_rl_v2_worker_885.py | `test_budget_report_rejects_garbage_budget` | 419 | 6 cases, branch-free, 0 assert(s) |
| tests/test_rl_v2_worker_885.py | `test_budget_report_rejects_structural_garbage_rows` | 436 | 6 cases, branch-free, 0 assert(s) |
| tests/test_runtime_fact_gate_341.py | `test_volatile_pattern_hits_subject_words` | 140 | 10 cases, branch-free, 1 assert(s) |
| tests/test_seven_arm_569.py | `test_multisample_validation_refuses` | 319 | 8 cases, branch-free, 0 assert(s) |
| tests/test_skill_store_1138.py | `test_invalid_names_refused_loudly` | 258 | 6 cases, branch-free, 0 assert(s) |
| tests/test_step_record.py | `TestSchemaFaces.test_missing_required_field_is_rejected` | 132 | 11 cases, branch-free, 0 assert(s) |
| tests/test_step_record.py | `TestSchemaFaces.test_illegal_confidence_is_rejected` | 201 | 6 cases, branch-free, 0 assert(s) |
| tests/test_step_record.py | `TestSchemaFaces.test_illegal_reward_is_rejected` | 234 | 6 cases, branch-free, 0 assert(s) |
| tests/test_subagent_injection.py | `TestRealShelfResolvability.test_real_citation_resolves` | 564 | 11 cases, branch-free, 1 assert(s) |
| tests/test_validate_index.py | `TestPass.test_every_category_id_passes` | 115 | 6 cases, branch-free, 1 assert(s) |
| tests/test_validate_index.py | `TestFail.test_missing_required_field_fails` | 144 | 7 cases, branch-free, 1 assert(s) |

