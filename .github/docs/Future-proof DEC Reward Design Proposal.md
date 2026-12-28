**Future-proof DEC Reward Design Proposal**  
*(Arcade / Casino mechanics + multi-game support while preserving auditable RTP)*

### Design Goals

- Keep the **strongest properties** of the current DEC Poker system:  
  - RTP only from real, confirmed on-chain `OrderExecution` evidence on a live `REWARD_ASSET/EVR` market  
  - Append-only, hash-chained payout ledger  
  - Messaging-channel events for cross-user reconciliation  
  - Raw-transaction-only transfers  
  - Assets always land on application-controlled addresses  
  - Restricted audit authority + immutable published policies  

- Make the **game layer** pluggable so new games can be added without rewriting the economic/audit core.

- Enforce **luck + skill**. Pure chance games are allowed only if they still require meaningful player decisions or interaction that affect outcome distribution in a measurable way.

---

### Core Abstraction: Game Type Registry

Replace the poker-specific models with a small set of generalized entities:

| Current (Poker)              | Generalized                          | Purpose |
|-----------------------------|--------------------------------------|--------|
| `DecPokerGameInstance`      | `GameInstance`                       | One running game configuration |
| `DecPokerHand`              | `GameRound` / `GameSession`          | Atomic play unit |
| `DecPokerPayoutPolicy`      | `PayoutPolicy` (versioned)           | Published odds + RTP evidence |
| `DecPokerPayoutLedgerEntry` | `PayoutLedgerEntry` (append-only)    | Immutable event log |
| House rules (hard-coded)    | `GameTypeDefinition` + `HouseRule`   | Pluggable game logic |

**New model: `GameTypeDefinition`**

```python
class GameTypeDefinition(models.Model):
    slug = models.SlugField(unique=True)          # "arcade_target", "skill_blackjack", "reaction_duel"
    name = models.CharField(...)
    category = models.CharField(choices=["arcade", "table", "skill", "hybrid"])
    requires_skill_component = models.BooleanField(default=True)
    min_player_decisions = models.PositiveSmallIntegerField(default=1)
    rng_requirements = models.JSONField(...)      # seed style, commit-reveal, etc.
    payout_schema_version = models.PositiveIntegerField()
    is_active = models.BooleanField(default=False)
    # Metadata pointing to the engine implementation
    engine_module = models.CharField(...)         # e.g. "games.engines.arcade_target"
    engine_config_schema = models.JSONField(...)  # JSON Schema for validation
```

Each concrete game registers itself with a small Python engine that implements a standard interface:

```python
class GameEngine(Protocol):
    def generate_round(self, config, server_seed, client_seed, player_actions) -> RoundResult: ...
    def calculate_expected_value(self, config, house_rule) -> ExpectedValue: ...
    def skill_score(self, player_actions, outcome) -> Decimal: ...  # 0–1
    def required_decisions(self) -> list[str]: ...
```

This keeps the economic layer completely independent of game logic.

---

### Reward & RTP Pipeline (Unchanged in Spirit, Generalized)

Every game still uses the same economic spine:

1. Player wagers **EVR**.
2. Wins pay a separate **reward asset** (unique or fungible sub-asset issued under a controlled issuer).
3. RTP is **never** published from theoretical odds alone.
4. A versioned `PayoutPolicy` is published only when a valid market valuation exists (same VWAP rules as today).
5. All reward assets created by the system are immediately transferred (raw tx) to application-controlled addresses and tracked for optimal spending.

**Generalized RTP formula** remains:

\[
\text{RTP\%} = \frac{E[\text{reward asset per round}] \times P_{\text{VWAP}}}{\text{wager EVR}} \times 100
\]

Where \(E[\ldots]\) comes from the game engine’s `calculate_expected_value()` under the active house rule, and \(P_{\text{VWAP}}\) comes only from confirmed on-chain executions.

---

### Arcade / Casino Mechanics That Satisfy Luck + Skill

Recommended design patterns that work well with the audit model:

| Pattern | Luck Component | Skill Component | Example Games |
|---------|----------------|-----------------|---------------|
| **Target + Multiplier** | Random multiplier / obstacle placement | Timing, accuracy, path choice | Shooting gallery, precision throw |
| **Imperfect Information Card** | Shuffled deck + random draws | Decision trees, pot odds, bluffing | Skill Blackjack, simplified Hold’em variants |
| **Resource Management + Events** | Stochastic events / weather | Allocation decisions under uncertainty | Arcade resource defense, survival runs |
| **Reaction + Shared Seed** | Shared commit-reveal RNG | Timing windows, prediction | Reaction duel, timing-based arcade |
| **Multiplayer Competitive** | Shared random seed | Relative skill ranking | 1v1 or small-group skill contests |

**Rules of the design**:

- Every round must record **player actions** that can be scored for skill.
- Pure lottery-style outcomes are rejected unless the player first makes at least one meaningful decision that changes the probability distribution.
- The engine must be able to produce a deterministic `RoundResult` given `(server_seed, client_seed, player_actions)`.
- Skill score is stored in the ledger (even if it does not directly affect payout) so future progressive or skill-based bonus systems can be added without rewriting history.

---

### Messaging Channel & Reconciliation (Future-Proof)

Keep the existing channel stages and simply generalize the aggregate types:

```text
game_instance_created
game_spend_recorded
game_reward_distributed
payout_policy_published
```

Add optional stages for richer games:

```text
game_round_started
game_player_action
game_round_settled
```

All events still go through the same fail-closed channel asset lineage + checksummed envelopes. The staff console continues to act as the **cross-user reconciliation surface**.

---

### Controlled Address & Spending Discipline

- Every newly issued reward asset (or any system-created asset) must be sent via **raw transaction** to an address derived from the system HDWallet (or a dedicated hot-wallet profile the application controls).
- Maintain an explicit `ControlledAssetPosition` table that tracks:
  - Asset name
  - Quantity
  - Controlling address / derivation path
  - Last known UTXO set
  - Optimal spending priority / consolidation policy

This satisfies your standing rule: “Any assets created locally must be sent to addresses that the application has control of and keep track of it for optimal spending.”

---

### Migration Path from Current DEC Poker

1. Introduce the new abstract models alongside the existing `DecPoker*` models.
2. Create a `GameTypeDefinition` for `"dec_poker"` that wraps the current engine.
3. Migrate existing instances, hands, policies, and ledger entries into the new tables (preserving all hashes and sequences).
4. Keep the old models as read-only views or soft-deprecate them.
5. New games register additional `GameTypeDefinition` entries and engines.

This avoids a big-bang rewrite while immediately enabling new game types.

---

### Suggested First New Game Types (After Poker)

1. **Arcade Precision Target**  
   - Player aims under time pressure + random wind/obstacles.  
   - Skill score based on accuracy + reaction time.  
   - Payout multiplier influenced by both skill and a commit-reveal RNG layer.

2. **Skill Blackjack (single-player vs house)**  
   - Classic rules with imperfect information.  
   - Player decisions (hit/stand/double/split) are recorded and scored.  
   - House rule variants remain versioned in the policy.

3. **Reaction Duel (1v1 or vs house)**  
   - Shared server seed, client seeds, timing windows.  
   - Pure skill ranking with a small luck modifier so RTP remains controllable.

---

### Implementation Priorities

1. Extract the current poker logic into a `DecPokerEngine` that implements the `GameEngine` protocol.
2. Introduce `GameTypeDefinition` + `GameInstance` / `GameRound` models.
3. Generalize the ledger and policy publication paths.
4. Add the controlled-address tracking table and enforce it on all system asset issuances.
5. Write the first non-poker engine (recommend Arcade Target) as the proof that the abstraction works.

---
