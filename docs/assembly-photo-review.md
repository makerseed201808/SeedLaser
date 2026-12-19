# 自动装配结果对照成品照片（2026-12-19）

做法：把每个能自动拼装的模型用默认参数生成 3D，渲染成图，和 boxes.py 上游仓库里这个模型的成品照片
（`static/samples/<模型名>.jpg`，就是 boxes.py 网站上每个模型页面的那张图）并排放在一起，人眼比对。

要注意的限制：

- 是 Claude 看缩略图比的，不是逐块板量出来的；「一致」指整体结构对得上（哪些板围成盒身、隔板在里面、盖子是另一组……）。
- 照片里的实物用的参数和默认参数不一定一样（比如格子数、层数不同），这种差别不算不一致。
- 「部分」= 只拼上了一部分板，拼上的这部分和照片对得上，其余的板平放在旁边。
- 只有 5 个手写配方的模型有程序上的逐块核对（`tests/py/test_joint_assembly.py`）。

## 和照片一致（62 个）

全部板都拼上：BinTray、ClosedBox、DiceTower、NotesHolder、OpenBox、SmallPartsTray2、WallPlaneHolder、ABox、BasedBox、BrickSorter、
DrillBox、StorageRack、StorageShelf、TwoPiece（盒身 + 盒盖两组）、TypeTray、UniversalBox、BirdHouse、BookHolder、CardHolder、
DisplayCase、Hook、MagazineFile、IntegratedHingeBox（盒身 + 盒盖两组）、SlidingDrawer（抽屉 + 外壳两组）、Spool、WallConsole、
WallHopper、WallRack、WallTypeTray。

部分：CardBox（没有盖）、Castle（只有塔）、CoinDisplay、DiceBox、EuroRackSkiff、GridfinityBase、GridfinityDrillBox、Matrix、SideHingeBox、
CompartmentBox（没有盖）、CoinBankSafe、Console2、DividerTray（没有活动隔板）、DrillStand、ElectronicsBox、HalfBox、HingeBox、
MakitaPowerSupply、OttoBody、OttoLegs、PirateChest、RackBox、Rack19Box、RoyalGame、SideDoorHousing、SmallPartsTray、TrafficLight、
WallDrillBox、FilamentSpool、Shadowbox（两个框）、FlexBox2、FlexBox3、ShutterBox（后三个只拼了不带活铰链的板）。

## 结构对，但摆的朝向不对（躺着或斜着，14 个）

DisplayShelf、DiscRack、SlantedTray、WallStairs、WallPliersHolder、PaintStorage（部分）、Dispenser（部分）、CanStorage（部分）、
GearBox（部分）、WallStackableBin（部分）、WallPinRow（部分）、BreadBox（部分）、FlexBook（部分）、Shoe（部分）。

朝向是按「立着的板在图纸上是正着画的」「最下面有底板」「生成器给板起的名字」猜的，这些模型猜错了；在 3D 里转一下能看，位置关系是对的。

## 上游没有照片，没法核对（5 个）

OrganPipe、DinRailBox、Keypad、Rack10Box、Rack19HalfWidth。

## 看过不对，已经关掉自动装配（保持平铺，5 个）

- TriangleLamp：三棱柱，相邻两面夹角 60°，现在的配合规则只有直角。
- UnevenHeightBox：一个斜顶盒子被拆成了两半。
- StackableBin：只拼出不成形的一小部分。
- Rotary：只拼出几段零散的条。
- PizzaShovel：只拼上 4 块，看不出是什么。

名单在 `model3d.JOINT_DENY`。
