From Stdlib Require Import Bool.

(* WindowServer observations are conservative. Unknown visibility is protected. *)
Definition start_background_placement
    (window_verified application_protected input_held capture_active : bool) : bool :=
  window_verified && negb (application_protected || input_held || capture_active).

Theorem background_placement_protects_desktop :
  forall verified protected held capturing,
    start_background_placement verified protected held capturing = true <->
    verified = true /\ protected = false /\ held = false /\ capturing = false.
Proof. destruct verified, protected, held, capturing; simpl; intuition discriminate. Qed.

Inductive BackgroundAccess := Ordinary | Isolated | YieldToUser.

Definition background_access (bound foreground takeover : bool) : BackgroundAccess :=
  if takeover || (bound && foreground) then YieldToUser
  else if bound then Isolated else Ordinary.

Theorem background_access_yields :
  forall bound foreground takeover,
    background_access bound foreground takeover = YieldToUser <->
    takeover = true \/ (bound = true /\ foreground = true).
Proof. destruct bound, foreground, takeover; simpl; intuition discriminate. Qed.
