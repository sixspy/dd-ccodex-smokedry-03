import { heatColor, heatInk } from "./heat_color.js";
import { kg } from "./format.js";
import { PendingStrip } from "./pending_strip.js";

const ACTIONS = [
  { cut: 3, label: "升降挂架" },
  { cut: 6, label: "双路抢挂" },
  { cut: 9, label: "错挂·整杆回退", extra: { choice: "整杆回退" } },
  { cut: 9, label: "错挂·影子隔离", extra: { choice: "影子隔离" } },
  { cut: 2, label: "启动干制计时" },
];

export const RodHeat = {
  components: { PendingStrip },
  props: ["rods", "rodNo", "shadow", "wishes"],
  emits: ["pick", "cut", "rack-action"],
  computed: {
    gridStyle() {
      const cols = this.rods ? this.rods.cols : 6;
      return { gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` };
    },
    selected() {
      if (!this.rods) {
        return null;
      }
      return this.rods.cells.find((cell) => cell.rod_no === this.rodNo) || null;
    },
    pendingWishes() {
      if (!this.selected || !Array.isArray(this.wishes)) {
        return [];
      }
      return this.wishes.filter(
        (wish) => wish.rod_no === this.selected.rod_no && wish.status === "pending",
      );
    },
    actions() {
      return ACTIONS;
    },
  },
  methods: {
    heatColor,
    heatInk,
    kg,
    rackAction(kind, extra = {}) {
      if (!this.selected) {
        return;
      }
      this.$emit("rack-action", { kind, rod_no: this.selected.rod_no, ...extra });
    },
  },
  template: `
    <section class="rod-page" v-if="rods">
      <div class="rod-head">
        <div>
          <strong>{{ rods.room_name }}</strong>
          <span class="num">占用 {{ rods.occupied_count }} / {{ rods.rod_count }} · 均热 {{ rods.mean_heat }}</span>
        </div>
        <div class="heat-legend">
          <i :style="{ background: heatColor(8) }"></i><span>空杆</span>
          <i :style="{ background: heatColor(40) }"></i><span>低热</span>
          <i :style="{ background: heatColor(62) }"></i><span>中热</span>
          <i :style="{ background: heatColor(88) }"></i><span>高热</span>
        </div>
      </div>
      <div class="rod-grid" :style="gridStyle">
        <button
          v-for="cell in rods.cells"
          :key="cell.rod_no"
          type="button"
          class="rod"
          :class="{ on: cell.rod_no === rodNo, empty: !cell.occupied, bad: cell.mis_origin || !cell.load_reviewed }"
          :style="{ background: heatColor(cell.heat), color: heatInk(cell.heat) }"
          @click="$emit('pick', cell.rod_no)"
        >
          <span class="rod-no">{{ cell.row_name }} {{ cell.rod_no }}</span>
          <span class="rod-cap">{{ cell.caption }}</span>
          <span class="rod-kg num">{{ cell.occupied ? cell.wet_kg : "" }}</span>
        </button>
      </div>
      <div class="rod-tape" v-if="selected">
        <strong>{{ selected.rod_no }}</strong>
        <span>{{ selected.caption }}</span>
        <span>额定 {{ kg(selected.rated_kg) }}</span>
        <span>在挂 {{ kg(selected.wet_kg) }} · {{ selected.pieces }} 件</span>
        <span>挂架 {{ selected.rack_name }}</span>
        <span v-if="selected.lots.length">批次 {{ selected.lots.join("、") }}</span>
        <span v-if="selected.origin_rooms.length">来源 {{ selected.origin_rooms.join("、") }}</span>
      </div>
      <section class="rack-lift-panel" v-if="selected">
        <div class="rack-lift-head">
          <strong>sm_f03 挂架升降</strong>
          <span class="rack-lift-state">
            {{ selected.rod_no }} · 档位 <b>{{ selected.rack_name }}</b>（{{ selected.rack_level }}）
            · 载重{{ selected.load_reviewed ? "已复核" : "未复核" }}
            · 在挂 {{ selected.wet_kg }} 公斤
          </span>
        </div>
        <p class="rack-lift-rule">主链路：挂杆载重未复核禁升降挂架。甲路把复核结论与挂架高度同事务整笔提交；乙路先把升架愿望记入影子匣，复核通过再原子升正。两路共用一本升架台账与一块互斥牌，空载重桩整笔作废。</p>
        <div class="rack-btn-row">
          <button class="rack-btn jia" type="button" @click="rackAction('jia')">甲 · 复核结论＋升架整笔</button>
          <button class="rack-btn yi" type="button" @click="rackAction('wish')">乙 · 记升架愿望入影子匣</button>
          <button class="rack-btn bump" type="button" @click="rackAction('bump')">互斥顶一档</button>
        </div>
        <div class="wish-pending" v-if="pendingWishes.length">
          <span class="wish-label">影子匣待批愿望：</span>
          <span class="wish-chip" v-for="wish in pendingWishes" :key="wish.id">
            {{ wish.wish_code }}（{{ wish.created_at }}）
            <button class="rack-btn approve" type="button" @click="rackAction('approve', { wish_id: wish.id })">
              复核通过·原子升正
            </button>
          </span>
        </div>
      </section>
      <p class="shadow-line" v-if="shadow && shadow.length">
        影子搁置：
        <span v-for="item in shadow" :key="item.blank_lot">{{ item.blank_lot }} {{ item.reason }}</span>
      </p>
      <PendingStrip :actions="actions" @cut="(cut, extra) => $emit('cut', cut, extra)" />
    </section>
    <p v-else class="wait">正在铺挂杆</p>
  `,
};
