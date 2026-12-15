/* 社区的挂载点：一处写，两处读。
 *
 * 服务端把它写成字面量（`src/oacp/community/routes.py` 的 `MOUNT` —— C1 把路径
 * 固定在相对 `apiBase` 的那个位置上）。客户端有两处要用它：社区页的客户端
 * （`community.js`）与面板的「门」探针（`communitydoor.js`）。
 *
 * 抄第二遍的失效方向特别坏：前缀一改，探针拿到 404，而 404 在这里的含义是
 * 「这个部署没有社区」—— 于是每个真有社区的部署里，门都会消失，还没有报错。
 * 所以两边都从这里取，`tests/test_community_js.py` 再把它钉回服务端的 `MOUNT`。
 */

/** 社区端点前缀，与 `community/routes.py` 的 `MOUNT` 必须是同一个字符串。 */
export const COMMUNITY_MOUNT = "/v1/community/v0";

/** 治理声明（policy）的资源路径（C2）。
 *
 * 客户端的 `call()` 与门探针都要拼它；写成两遍就又是同一个漂移问题 ——
 * 而这里的漂移方向很坏：探针拼错会得到 404，被读成「没有社区」。 */
export const COMMUNITY_POLICY_PATH = "/policy";

/** 一次社区**数据**请求最多等多久（毫秒）。
 *
 * 一个数字写两遍就会漂：社区客户端的 `call()` 与面板的门探针都要期限，而两处
 * 各写 `15000` 时，改一处、忘一处不会有任何测试变红。所以字面量只在这里出现。 */
export const REQUEST_TIMEOUT_MS = 15_000;

/** 面板那道「门」的期限（毫秒），比数据请求短得多。
 *
 * 两者不是同一个语义：`REQUEST_TIMEOUT_MS` 界的是**人正在等**的请求（发帖、
 * 翻页，`busy`/`loading` 都有 pending 态）；门探针界的是一个 **UI 判断** ——
 * 它没有 pending 态，超时的后果就是「侧栏没有这个入口」，而且不重试。
 * 借 15s 给它，意味着一次瞬时故障会让入口整场消失；3s 够正常往返，
 * 也不至于让人对着一个没有入口的侧栏发呆。 */
export const PROBE_TIMEOUT_MS = 3_000;
