From Stdlib Require Import Bool NArith Lia.
Open Scope N_scope.

(* A reference points to a retained platform element and process identity.
   A bounded read window limits those native handles. An app exiting
   invalidates its references independently of their age. *)
Definition retained_read (age : N) : bool := age <? 8.

Definition reference_live (age : N) (terminated : bool) : bool :=
  retained_read age && negb terminated.

Theorem reference_live_contract age terminated :
  reference_live age terminated = true <-> age < 8 /\ terminated = false.
Proof.
  unfold reference_live, retained_read.
  rewrite andb_true_iff, N.ltb_lt, negb_true_iff. reflexivity.
Qed.

(* Matching geometry identifies a single destination when possible. A title
   only disambiguates matching geometry when exactly one candidate has it. *)
Inductive window_match := Unmatched | Ambiguous | Geometry | Title.

Definition choose_window (geometry title : N) : window_match :=
  if geometry =? 0 then Unmatched else
  if geometry =? 1 then Geometry else
  if title =? 1 then Title else Ambiguous.

Theorem choose_window_geometry_contract geometry title :
  choose_window geometry title = Geometry <-> geometry = 1.
Proof.
  unfold choose_window. destruct (geometry =? 0) eqn:empty.
  - apply N.eqb_eq in empty. subst. split; discriminate.
  - destruct (geometry =? 1) eqn:one.
    + now rewrite N.eqb_eq in one.
    + rewrite N.eqb_neq in one. destruct (title =? 1); intuition discriminate.
Qed.

Theorem choose_window_title_contract geometry title :
  choose_window geometry title = Title <-> 1 < geometry /\ title = 1.
Proof.
  unfold choose_window. destruct (geometry =? 0) eqn:empty.
  - apply N.eqb_eq in empty. subst. split; [discriminate | intros [? _]; lia].
  - destruct (geometry =? 1) eqn:one.
    + apply N.eqb_eq in one. subst. split; [discriminate | intros [? _]; lia].
    + apply N.eqb_neq in empty, one. destruct (title =? 1) eqn:named.
      * apply N.eqb_eq in named. split; [intros _; split; lia | reflexivity].
      * apply N.eqb_neq in named. intuition discriminate.
Qed.

(* A recovery request can affect the desktop only while the original window
   still belongs to its original process and has no ready input destination. *)
Definition request_window_restore (original_owner ready : bool) : bool :=
  original_owner && negb ready.

Theorem window_restore_request_contract original_owner ready :
  request_window_restore original_owner ready = true <->
  original_owner = true /\ ready = false.
Proof. unfold request_window_restore. now rewrite andb_true_iff, negb_true_iff. Qed.

(* A sample can satisfy a wait before the deadline. A late sample may still
   be returned as evidence, but it cannot satisfy the wait. *)
Inductive ui_wait_decision := UiMatched | UiTimedOut | UiReadAgain.

Definition ui_wait_decision_for (matched expired : bool) : ui_wait_decision :=
  if expired then UiTimedOut else if matched then UiMatched else UiReadAgain.

Theorem ui_wait_decision_contract matched expired :
  (ui_wait_decision_for matched expired = UiMatched <->
    matched = true /\ expired = false) /\
  (ui_wait_decision_for matched expired = UiTimedOut <-> expired = true) /\
  (ui_wait_decision_for matched expired = UiReadAgain <->
    matched = false /\ expired = false).
Proof. destruct matched, expired; simpl; intuition discriminate. Qed.

(* Text dispatch requires the platform's observations of an editable field
   and matching keyboard focus within the target process. These observations
   authorize an attempt at dispatch. They do not freeze the desktop. *)
Inductive insertion := Insert | NotEditable | NotFocused.

Definition authorize_insertion (text_role writable disabled same_element : bool)
  : insertion :=
  if text_role && writable && negb disabled then
    if same_element then Insert else NotFocused
  else NotEditable.

Theorem authorize_insertion_contract role writable disabled focused :
  authorize_insertion role writable disabled focused = Insert <->
  role = true /\ writable = true /\ disabled = false /\ focused = true.
Proof. destruct role, writable, disabled, focused; simpl; intuition discriminate. Qed.

(* A local UI workflow can dispatch only against an observed, enabled row in
   its window, with an advertised action and a remaining step budget. *)
Definition flow_dispatch (ready visible enabled advertised : bool) (sent budget : N) :=
  ready && visible && enabled && advertised && (sent <? budget).

Theorem flow_dispatch_contract ready visible enabled advertised sent budget :
  flow_dispatch ready visible enabled advertised sent budget = true <->
  ready = true /\ visible = true /\ enabled = true /\ advertised = true /\ sent < budget.
Proof. unfold flow_dispatch. rewrite !andb_true_iff, N.ltb_lt. tauto. Qed.

Definition child_page_end (total offset limit : N) : N := N.min total (offset + limit).
Theorem child_page_end_contract total offset limit :
  offset < total -> 0 < limit ->
  offset < child_page_end total offset limit <= total /\
  child_page_end total offset limit <= offset + limit.
Proof. unfold child_page_end. destruct (N.min_spec total (offset + limit)) as [[? ->]|[? ->]]; lia. Qed.

Inductive named_action := IncompleteView | MissingControl | AmbiguousControl |
  DisabledControl | UnsupportedAction | AlreadySatisfied | SendNamedAction.

Definition named_action_for (complete : bool) (matches : N)
    (enabled supported satisfied : bool) : named_action :=
  if negb complete then IncompleteView else
  if matches =? 0 then MissingControl else
  if negb (matches =? 1) then AmbiguousControl else
  if satisfied then AlreadySatisfied else
  if negb enabled then DisabledControl else
  if supported then SendNamedAction else UnsupportedAction.

Theorem sends_named_action_only_on_unique_live_control complete count enabled supported satisfied :
  named_action_for complete count enabled supported satisfied = SendNamedAction ->
  complete = true /\ count = 1 /\ enabled = true /\ supported = true /\ satisfied = false.
Proof.
  unfold named_action_for. destruct complete, enabled, supported, satisfied;
    simpl; destruct (count =? 0) eqn:Z; simpl; try discriminate;
    destruct (count =? 1) eqn:O; simpl; try discriminate;
    intros; apply N.eqb_eq in O; intuition.
Qed.

(* A press can close or replace its window. Without an explicit expectation,
   its result is the dispatch receipt and the caller chooses what to observe. *)
Definition named_action_requires_observation (press has_expectation : bool) : bool :=
  negb press || has_expectation.

Theorem named_action_requires_observation_contract press has_expectation :
  named_action_requires_observation press has_expectation = false <->
    press = true /\ has_expectation = false.
Proof. destruct press, has_expectation; simpl; intuition discriminate. Qed.

Definition editor_value_dispatch (web focused cancelled : bool) : bool :=
  negb cancelled && (negb web || focused).
Theorem web_value_requires_live_focus focused cancelled :
  editor_value_dispatch true focused cancelled = true <->
    cancelled = false /\ focused = true.
Proof. destruct focused, cancelled; simpl; intuition discriminate. Qed.

(* The platform compares the current file URL with the one observed in the panel.
   A recycled row cannot authorize opening a different file. *)
Definition file_open_dispatch (same_file cancelled : bool) := same_file && negb cancelled.

Theorem file_open_requires_current_path same_file cancelled :
  file_open_dispatch same_file cancelled = true <-> same_file = true /\ cancelled = false.
Proof. unfold file_open_dispatch. now rewrite andb_true_iff, negb_true_iff. Qed.

(* A detached popup must newly appear in the target window and show its current
   selection over the field. An open-panel button acts on the table selection. *)
Definition detached_menu_for (clear_before unique_menu current_item_at_field : bool) :=
  clear_before && unique_menu && current_item_at_field.

Theorem detached_menu_requires_anchor a b c :
  detached_menu_for a b c = true <-> a = true /\ b = true /\ c = true.
Proof. destruct a, b, c; simpl; intuition discriminate. Qed.

Definition panel_confirm_for (same_panel only_selected_row current_path cancelled : bool) :=
  same_panel && only_selected_row && file_open_dispatch current_path cancelled.

Theorem panel_confirm_requires_selected_file a b c d :
  panel_confirm_for a b c d = true <-> a = true /\ b = true /\ c = true /\ d = false.
Proof. destruct a, b, c, d; simpl; intuition discriminate. Qed.

(* Wayland clients can report window-local coordinates only. A nonempty
   common title must identify one window on BOTH sides of the PID join.
   Without a title, both inventories must be singletons. *)
Definition wayland_window_pair (same_owner conflicting_titles : bool)
    (compositor_candidates accessible_candidates : N) : bool :=
  same_owner && negb conflicting_titles &&
  (compositor_candidates =? 1) && (accessible_candidates =? 1).

Theorem wayland_window_pair_contract owner conflict windows roots :
  wayland_window_pair owner conflict windows roots = true <->
  owner = true /\ conflict = false /\ windows = 1 /\ roots = 1.
Proof.
  unfold wayland_window_pair. rewrite !andb_true_iff, !N.eqb_eq, negb_true_iff.
  tauto.
Qed.
