From Stdlib Require Import Bool NArith.
Open Scope N_scope.

(* Budget the library after replacing any earlier body under the same name. *)
Definition script_library_fits (count bytes : N) :=
  (count <=? 64) && (bytes <=? 262144).

Theorem script_library_fits_contract count bytes :
  script_library_fits count bytes = true <-> count <= 64 /\ bytes <= 262144.
Proof. unfold script_library_fits. now rewrite andb_true_iff, !N.leb_le. Qed.
