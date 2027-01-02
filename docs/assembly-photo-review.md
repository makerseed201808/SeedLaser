# 自动装配结果对照成品照片（2027-01-01，通用算法）

这里看的是「拼对」（和实物一样），不是「能咬合」。能不能咬合由程序判定，见 `docs/assembly-survey.md`。

做法：把每个能自动拼装的模型用默认参数生成 3D，渲染成图，和 boxes.py 上游仓库里这个模型的成品照片
（`static/samples/<模型名>.jpg`，就是 boxes.py 网站上每个模型页面的那张图）并排放在一起，人眼比对。

要注意的限制：

- 是 Claude 看缩略图比的，不是逐块板量出来的；「一致」指整体结构对得上（哪些板围成盒身、隔板在里面、盖子是另一件……）。
  前后板换一下、某块板正反面反了这类细节，缩略图上看不出来。
- 照片里的实物用的参数和默认参数不一定一样（长宽高、格子数、层数），这种差别不算不一致。
- 只有 5 个手写配方的模型有程序上的逐块核对（`tests/py/test_joint_assembly.py`）；另有 197 道随机参数的题用配方当标准答案，见 `docs/assembly-algorithm.md`。

## 全部板都拼上，和照片一致（69 个）

ABox、AngledBox、BasedBox、BinTray、BirdHouse、BookHolder、BrickSorter、CardHolder、Castle、ClosedBox、CompartmentBox（盒身 + 盖）、Console、
Desksign、DiceBox（两半）、DiceTower、DiscRack、DisplayCase、DisplayShelf、DoubleFlexDoorBox、DrillBox、EuroRackSkiff、FlexBox、FlexBox2、FlexBox3、
FlexBox4、FlexBox5、HeartBox、Hook、IntegratedHingeBox（盒身 + 盖）、
KeyHolder、LBeam、LaptopStand、MagazineFile、NotesHolder、OpenBox、PhoneHolder、PirateChest（箱身 + 盖）、RegularBox、RegularStarBox（两半）、
RoundedBox、SBCMicroRack、Shoe、SlantedTray、SlidingDrawer（抽屉 + 外壳）、SmallPartsTray2、SpicesRack、Spool、StorageRack、StorageShelf、Tetris、TrayInsert、
TwoPiece（盒身 + 盒盖）、TypeTray、UBox（照片是倒扣着拍的）、UnevenHeightBox（盒身 + 斜口盖）、UniversalBox、WallCaliper、WallConsole、WallDrillBox、WallHopper、
WallPinRow、WallPlaneHolder、WallPliersHolder、WallRack、WallSlottedHolder、WallStairs、WallTypeTray、WallWrenchHolder、ZBeam。

## 拼上了一部分，这部分和照片对得上，其余的板平放在旁边（41 个）

- 剩下的是在滑槽里滑动的卷帘门和胶粘的导轨，没有卡榫：BreadBox、ShutterBox。
- 剩下的是锁扣上叠起来的小片，没有卡榫：FlexBook（13 块里 6 块）。
- 剩下的板上没有卡榫（标签、垫片、旋钮、齿轮、螺丝固定的盖子、活动隔板、斜坡板）：CanStorage、CardBox、Dispenser、DividerTray、ElectronicsBox、
  FatBallDispenser、FilamentSpool、GearBox、GridfinityBase、GridfinityDrillBox、HingeBox、LaserClamp、MakitaPowerSupply、Matrix、OttoBody、
  OttoLegs、PaintStorage、PizzaShovel、Rack19Box、RackBox、RollHolder、RoyalGame、Shadowbox、SideHingeBox、SmallPartsTray、StackableBin、
  TrafficLight、WallRollHolder、WallStackableBin、WineRack。
- 剩下的板有卡榫，但算法没装上：AgricolaInsert（100 块里 34 块，几个带半槽隔板的小盒）、CoinBankSafe（门和转盘 11 块）、SideDoorHousing（门 10 块）、
  Console2（后板等 3 块）、HobbyCase（2 块）、CoinDisplay（托币的两块板叠在一起插进双倍深的槽）。
- 上游图纸本身有问题，装不全：HalfBox（底板少画一排插孔，第三块撑板没处插）、DrillStand（右侧板少一排插孔）。

## 结构对，但有出入（2 个）

- AngledCutJig：前面的小挡板单独成了一件，照片里是接在主体上的。
- WallChiselHolder：撑板都插在背板上了，顶板没接上——上游把 9 个插孔画到了板外面。

## 上游没有照片，没法核对（10 个）

DinRailBox、Keypad、NemaMount、OrganPipe、PoleHook、Rack10Box、Rack19HalfWidth、RoundedRegularBox、SevenSegmentClock、TriangleLamp。
其中 Keypad 的底板装不上：上游把底板的齿画成 6 mm 一格，侧板是 12.5 mm 一格，对不上。

## 看过不对，关掉自动装配（保持平铺，6 个）

- AirPurifier：大半块板没装对地方。（Arcade 原来也在这里；2027-01-02 修好上游侧板图纸、改了选起点的规则后和照片一致：斜的侧板、带喇叭孔的面板、键盘面板、放屏幕的开口都对，12 块里装上 10 块，`tests/py/test_arcade.py`。）
- CarbonFilter：124 块板只拼出几段散件。
- Rotary：55 块只拼出几段零散的条。
- Silverware（餐具篮）：上游图纸里侧壁的插孔低了 3 mm（画侧壁的 `surroundingWall` 没算底边插孔那一条的宽度），中间的隔板插不进去。
  **切出来也会装不上**，要用的话先在二维画板里把侧壁上的插孔往上挪 3 mm（没有实际切过）。
- SevenSegmentPattern：是一组孔的图案，不是盒子。

名单在 `model3d.JOINT_DENY`。

## 和上一次（2026-12-19）比

- 以前关掉的 TriangleLamp、UnevenHeightBox、StackableBin、PizzaShovel 现在能拼，已经打开。
- 以前朝向躺着或斜着的 14 个（DisplayShelf、DiscRack、SlantedTray……）已经摆正。大部分靠算法自己判断（图纸正着画的墙板、矮的一边朝前），
  11 个猜不准的按照片定了朝向，写在 `model3d.STAND`。
- 板件清单补全了 28 个模型漏掉的板，所以 MagazineFile、WallSlottedHolder、PhoneHolder 这些的板数和以前不一样。
