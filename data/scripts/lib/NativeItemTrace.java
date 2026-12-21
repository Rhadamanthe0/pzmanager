import java.nio.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import org.json.*;
import zombie.inventory.*;
import zombie.inventory.types.*;

/** Exact boundaries reported by real loader calls, including nested bags.
 * Error (not Exception) prevents the game's tolerant catch from hiding loss. */
public final class NativeItemTrace {
    private static ByteBuffer root;
    private static int envelopeVersion;
    private static final ArrayDeque<JSONObject> stack=new ArrayDeque<>();
    private static final List<JSONObject> records=new ArrayList<>();
    public static final class Refusal extends Error {
        Refusal(String message) { super(message); }
    }
    /** Verified save formats; anything else, including 250 and 252, is refused.
     * Formats 249/251/253 require a JAR whose world version reaches 253 (PZ 42.23). */
    public static boolean supports(int version) { int jar=zombie.iso.IsoWorld.getWorldVersion(); return jar>=253 && (version==249 || version==251 || version==253) && version<=jar; }
    public static void begin(ByteBuffer input,int version) {
        if(root!=null) throw new Refusal("Nested storage validation");
        if(!supports(version)) throw new Refusal("Unsupported storage version "+version);
        envelopeVersion=version;
        root=input; stack.clear();records.clear();
    }
    public static JSONArray finish() {
        if(root==null || !stack.isEmpty()) throw new Refusal("Incomplete native inventory trace");
        root=null;
        return new JSONArray(records);
    }
    public static void enter(ByteBuffer input,int version) {
        if(root==null) return;
        if(input!=root || version!=envelopeVersion || input.remaining()<11) throw new Refusal("Unsupported inventory buffer/version");
        int start=input.position(),length=input.getInt(start);
        long end=(long)start+4+length;
        if(length<7 || end>input.limit() || end>Integer.MAX_VALUE) throw new Refusal("Invalid inventory boundary");
        if(!stack.isEmpty() && end>stack.peek().getInt("record_end")) throw new Refusal("Child outside parent item");
        JSONObject record=new JSONObject().put("record_start",start).put("record_end",(int)end)
            .put("registry_id",(int)input.getShort(start+4)).put("parent",stack.isEmpty()?-1:stack.peek().getInt("record_start"))
            .put("version",version);
        stack.push(record);records.add(record);
    }
    public static void consumed(ByteBuffer input) {
        if(root==null) return;
        if(input!=root || stack.isEmpty() || input.position()!=stack.peek().getInt("record_end"))
            throw new Refusal("Native item loader did not consume its complete envelope");
        stack.peek().put("consumed",true);
    }
    public static void exit(InventoryItem item,ByteBuffer input) {
        if(root==null) return;
        if(input!=root || stack.isEmpty()) throw new Refusal("Unbalanced native inventory trace");
        JSONObject record=stack.peek();
        if(item==null || !record.optBoolean("consumed") || input.position()!=record.getInt("record_end"))
            throw new Refusal("Native loader ignored or truncated item rid="+record.getInt("registry_id")+" at "+record.getInt("record_start")+" consumed="+record.optBoolean("consumed")+" null="+(item==null));
        storedCorpse(item,input,record);
        stack.pop();
        String kind=item instanceof Literature?"Literature":item instanceof InventoryContainer?"InventoryContainer":item.getClass().getSimpleName();
        String registryType=zombie.world.WorldDictionary.getItemTypeFromID((short)record.getInt("registry_id"));
        if(registryType==null) throw new Refusal("Missing canonical inventory registry type");
        record.remove("consumed");record.put("class",kind).put("itemType",item.getFullType())
            .put("registryType",registryType).put("itemId",item.getID());
    }
    /** A corpse kept as an item stores a complete body, with its own save
     * version, in byteData. PZ reads it later, when the corpse is dropped. Read it
     * now, in place, so that the books it carries also get proven boundaries. */
    private static void storedCorpse(InventoryItem item,ByteBuffer input,JSONObject record) {
        if(!item.isHumanCorpse() && !item.isAnimalCorpse() || item.getByteData()==null) return;
        ByteBuffer copy=item.getByteData().duplicate();copy.rewind();
        byte[] body=new byte[copy.remaining()];copy.get(body);
        if(!text(body).contains("NeatWriting")) return;
        int start=record.getInt("record_start"),end=record.getInt("record_end");
        byte[] bytes=new byte[end-start];input.get(start,bytes);
        String saved=text(ByteBuffer.allocate(4+body.length).putInt(body.length).put(body).array());
        int at=text(bytes).indexOf(saved);
        if(at<0 || text(bytes).indexOf(saved,at+1)>=0) throw new Refusal("Ambiguous stored corpse");
        int from=start+at+4,to=from+body.length,outer=envelopeVersion;
        if(body.length<8 || !text(body).startsWith("WVER")) throw new Refusal("Invalid stored corpse header");
        int version=input.getInt(from+4);
        if(!supports(version)) throw new Refusal("Unsupported stored corpse version "+version);
        envelopeVersion=version;input.position(from+8);
        try { new zombie.iso.objects.IsoDeadBody(zombie.iso.IsoWorld.instance.currentCell).load(input,version); }
        catch(Exception error) { throw new Refusal("Unreadable stored corpse: "+error); }
        if(input.position()!=to || stack.peek()!=record) throw new Refusal("Incomplete stored corpse");
        envelopeVersion=outer;input.position(end);
        record.put("body_start",from).put("body_end",to);
    }
    private static String text(byte[] bytes) { return new String(bytes,StandardCharsets.ISO_8859_1); }
}
