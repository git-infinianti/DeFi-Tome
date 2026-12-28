In UTXO-based asset blockchains—such as **Ravencoin** or its code forks like **Evrmore**—a **Message Channel Asset** is a specialized, non-reissuable asset specifically created for broadcasting on-chain notifications or messages to target audiences.

Here is how message channel assets work and how subscription operates:

---

## How Message Channel Assets Work

1. **Creation & Naming Syntax:**
* Creation requires possessing the **Ownership Asset** (e.g., `MYASSET!`) of a main asset or sub-asset.
* The name takes the format: `[MAIN_ASSET]~[CHANNEL_NAME]` (for example, `MYCOMPANY~ANNOUNCEMENTS`).
* Creating a message channel incurs an on-chain fee/burn cost and issues exactly **1 channel token**.


2. **Broadcasting Messages:**
* To broadcast a message, the channel asset holder performs a transaction sending the message channel token back to their own address (a self-send transaction).
* Attached to this broadcast transaction is an IPFS hash or metadata pointer containing the message payload.


3. **Purpose:**
* Message channels provide dedicated, organized sub-streams attached to an overarching brand or parent asset, separating general token activity from official broadcast channels.



---

## Who Can Subscribe to a Channel?

* **Anyone holding the parent or target asset** (or watching the channel on-chain) can subscribe.
* **How "Subscription" Works:** Subscribing is passive and client-side. Wallet clients, block explorers, or custom software monitor the blockchain network.
* **Target Audience:** When a broadcast is sent on a channel attached to `MYASSET` (like `MYASSET~NEWS`), any wallet client configured to listen for broadcasts related to addresses holding `MYASSET` or `MYASSET~NEWS` will render the notification or IPFS message to the user.

